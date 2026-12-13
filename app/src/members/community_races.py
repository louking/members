'''
community_races - sync training program registrants to FSRC Community groups (#740)
===================================================================================

Training programs are RunSignup races, listed in the trainingprogram table. The
programs naming a communitygroup must share one race, e.g., the seasons of one
program, each season its own event. The group holds the registrants of that race's
latest event, the one starting last. Two cron commands keep it in step:

* flask community syncraces: the full sync, every few hours. Adds and removes, like
  syncclub. The group keeps its registrants after the event is over. When the race
  is renewed for the next season, the new event is the latest, and the group is
  cleared until people register for it. See sync_programs().
* flask community syncraces-new: the incremental sync, every few minutes. Adds the
  latest event's registrants whose registration_id is above the highest one the last
  run saw, while the event's registration is open. See sync_new_registrants().

Neither uses the programs' open and close dates, which only control coach access
(#749). Concurrent events in a group's race aren't supported: the latest event must
start after all the others.

A registrant's RunSignup email may not be on their FSRC Community account, e.g., if
they registered with a different email than their club membership's. A registrant
whose email isn't on any account is matched to a current club membership, see
TrainingProgramCommunitySyncManager.resolve_emails(). Both commands use it, so they
agree on who belongs in the group.
'''

# standard
from datetime import date, datetime, timedelta, timezone
from logging import DEBUG, WARNING

# pypi
from flask import current_app, g
from fasteners import InterProcessLock
from fluent_discourse import DiscourseError

# homegrown
from .community import RsuUserCommunitySyncManager, normalize_email, report_rsu_failure, COMMUNITY_LOCKFILE
from .helpers import make_runsignup_fluent_client, rsu_get, RsuResponseError
from .model import db, TrainingProgram, TrainingProgramSyncState, Membership, Member, localinterest_query_params, \
    TRAININGPROGRAM_GROUP_PREFIX, TRAININGPROGRAM_GROUP_MODS_SUFFIX

# participants fetched per RunSignup call
PROGRAM_PARTICIPANTS_PER_PAGE = 2500

# syncraces-new refreshes the group's latest event and its registration window from
# RunSignup this often, so changes the race director makes, e.g., renewing the race,
# are picked up without a race call on every poll. The full sync also refreshes them
REGISTRATION_REFRESH_EVERY = timedelta(days=1)

# syncraces-new keeps polling this long after registration closes, so a registration
# made just before the close isn't left to the full sync
REGISTRATION_CLOSE_MARGIN = timedelta(hours=1)

# syncraces-new keeps checking a registrant it left out, because they aren't in a group
# the program's group requires (#750), for this long after they registered. Someone who
# joins the club and registers right away may be checked before syncclub-new has added
# them to the club members group. After this they are left to the full sync
LEFT_OUT_RETRY_FOR = timedelta(hours=1)

# RunSignup race and registration times, e.g., '8/9/2026 00:01', race local time
RSU_RACE_TIME_FORMAT = '%m/%d/%Y %H:%M'


def _utcnow():
    '''
    :return: naive UTC now, as stored in TrainingProgramSyncState
    '''
    return datetime.now(timezone.utc).replace(tzinfo=None)


def registration_time(participant):
    '''
    :param participant: participant from RunSignup
    :return: when they registered, naive race local time to the minute, or None if
        RunSignup didn't give a time this can read
    '''
    try:
        return datetime.strptime(participant.get('registration_date') or '', RSU_RACE_TIME_FORMAT)
    except ValueError:
        return None


def fetch_race(rsu, race_id):
    '''
    get a race, with all its events, from RunSignup

    :param rsu: fluent RunSignup client
    :param race_id: RunSignup race id
    :return: race from GET /race/:race_id
    :raises RsuResponseError: the RunSignup request failed
    '''
    # https://runsignup.com/API/race/:race_id/GET
    # no timeout: cron has no one waiting
    return rsu_get(rsu.race._(race_id).params({'most_recent_events_only': 'F'}), f'race {race_id}')['race']


def latest_event(race):
    '''
    find a race's latest event, the one starting last, and its registration window

    :param race: race from fetch_race()
    :return: (event_id, regopens, regcloses), where regopens is the earliest
        registration open and regcloses the latest close across the event's
        registration periods, naive race local time, or None if it has none
    :raises ValueError: the race has no events, or more than one starts last
    '''
    race_id = race.get('race_id')
    starts = []
    for event in race.get('events') or []:
        try:
            starts.append((datetime.strptime(event.get('start_time') or '', RSU_RACE_TIME_FORMAT), event))
        except ValueError:
            current_app.logger.warning(f'latest_event(): race {race_id} event {event.get("event_id")} has '
                                       f'unexpected start_time {event.get("start_time")!r}, skipped')
    if not starts:
        raise ValueError(f'race {race_id} has no events')
    start = max(s for s, _ in starts)
    latest = [event for s, event in starts if s == start]
    if len(latest) > 1:
        raise ValueError(f'race {race_id} has {len(latest)} events starting {start}, events '
                         f'{[e["event_id"] for e in latest]}; the latest event must start after all the others')
    event = latest[0]

    opens = []
    closes = []
    for period in event.get('registration_periods') or []:
        try:
            opens.append(datetime.strptime(period['registration_opens'], RSU_RACE_TIME_FORMAT))
            closes.append(datetime.strptime(period['registration_closes'], RSU_RACE_TIME_FORMAT))
        except (KeyError, TypeError, ValueError):
            current_app.logger.warning(f'latest_event(): race {race_id} event {event.get("event_id")} has '
                                       f'unexpected registration period {period!r}, skipped')
    return event['event_id'], min(opens, default=None), max(closes, default=None)


def fetch_registrants(rsu, race_id, event_id, after_registration_id=None):
    '''
    get an event's registrants from RunSignup

    :param rsu: fluent RunSignup client
    :param race_id: RunSignup race id
    :param event_id: RunSignup event id
    :param after_registration_id: if given, only registrations above it are returned
    :return: {registration_id: participant, ...}
    :raises RsuResponseError: a RunSignup request failed
    '''
    params = {
        'event_id': event_id,
        'results_per_page': PROGRAM_PARTICIPANTS_PER_PAGE,
    }
    if after_registration_id is not None:
        params['after_registration_id'] = after_registration_id

    registrants = {}
    page = 1
    while True:
        # https://runsignup.com/API/race/:race_id/participants/GET
        # one entry per event, each with its own participants list
        resp = rsu_get(rsu.race._(race_id).participants.params(dict(params, page=page)),
                       f'race {race_id} event {event_id} participants page {page}')
        count = 0
        for entry in resp:
            participants = entry.get('participants') or []
            count += len(participants)
            for p in participants:
                registrants[p['registration_id']] = p
        if count < PROGRAM_PARTICIPANTS_PER_PAGE:
            break
        page += 1
    return registrants


def membership_emails(localinterest, user, ondate):
    '''
    find the emails of the current club memberships matching a RunSignup user

    Matches the user's RunSignup user_id against membership.svc_member_id first, which
    finds a member who registered from their own RunSignup account with a different
    email. If none match, matches first name, last name and birth date against the
    member table, which is how RunSignup checks a training program registrant is a
    club member.

    :param localinterest: LocalInterest
    :param user: participant's 'user' record from RunSignup
    :param ondate: date the membership must be current on
    :return: set of normalized emails, empty if no current membership matches
    '''
    current = [Membership.interest == localinterest,
               Membership.start_date <= ondate,
               Membership.end_date >= ondate]

    memberships = []
    if user.get('user_id'):
        memberships = Membership.query.filter(Membership.svc_member_id == str(user['user_id']), *current).all()

    if not memberships:
        first_name = (user.get('first_name') or '').strip()
        last_name = (user.get('last_name') or '').strip()
        try:
            dob = date.fromisoformat(user.get('dob') or '')
        except ValueError:
            dob = None
        if first_name and last_name and dob:
            memberships = (Membership.query.join(Member, Membership.member_id == Member.id)
                           .filter(Member.given_name == first_name, Member.family_name == last_name,
                                   Member.dob == dob, *current)
                           .all())

    return {normalize_email(m.email) for m in memberships if normalize_email(m.email)}


class TrainingProgramCommunitySyncManager(RsuUserCommunitySyncManager):
    '''
    sync the registrants of a training program race's latest event to an FSRC Community group

    import_group() is the full sync, see sync_programs(). import_new() is the
    incremental sync, see sync_new_registrants().

    :param interest: interest short name
    :param groupname: FSRC Community group, named by the training programs
    :param race_id: the programs' RunSignup race id
    :param skipemail: if True, don't send email for new invites
    :param dryrun: if True, print each Discourse write instead of making it, and leave
        the stored sync state alone
    '''

    def __init__(self, interest, groupname, race_id, skipemail, dryrun=False):
        RsuUserCommunitySyncManager.__init__(self, interest, groupname, skipemail, dryrun)
        self.interest = interest
        self.race_id = race_id
        self.rsu = make_runsignup_fluent_client()
        self.email2user = None

    def get_email(self, svcuser):
        '''
        get the email to sync for a participant

        :param svcuser: participant from RunSignup, after resolve_emails()
        :return: the matched club membership's email, else the registration's,
            stripped and lower case
        '''
        return svcuser.get('sync_email') or normalize_email(svcuser['user']['email'])

    def resolve_emails(self, participants, unmatched_level, seen=()):
        '''
        pick the email to sync for each participant whose email is on no FSRC Community account

        If exactly one email from the participant's current club memberships (see
        membership_emails()) is on an account, it is stored in the participant's
        'sync_email', so that account is added to the group instead of the
        registration's email being invited. Otherwise the registration's email is
        invited, as before, and that's logged.

        Requires self.email2user.

        :param participants: participants from RunSignup
        :param unmatched_level: log level for a participant who is invited, WARNING for
            syncraces-new, DEBUG for the full sync, which sees them on every run
        :param seen: registration_ids an earlier run already logged, logged at DEBUG
        '''
        localinterest = localinterest_query_params()['interest']
        ondate = date.today()
        for p in participants:
            email = normalize_email(p['user'].get('email'))
            if email in self.email2user:
                continue
            emails = membership_emails(localinterest, p['user'], ondate)
            onaccount = {e for e in emails if e in self.email2user}
            if len(emails) == 1 and onaccount:
                p['sync_email'] = onaccount.pop()
                current_app.logger.debug(f'{self.resolve_emails.__qualname__}(): {self.communitygroupname}: registration '
                                         f'{p["registration_id"]} email {email} matched club membership email '
                                         f'{p["sync_email"]}')
                continue
            if not emails:
                reason = 'no current club membership matches'
            elif len(emails) > 1:
                reason = f'{len(emails)} current club membership emails match'
            else:
                reason = 'the matching club membership email is on no account either'
            current_app.logger.log(DEBUG if p['registration_id'] in seen else unmatched_level,
                                   f'{self.resolve_emails.__qualname__}(): {self.communitygroupname}: registration '
                                   f'{p["registration_id"]} email {email} is on no FSRC Community account and '
                                   f'{reason}, inviting it')

    def _state(self):
        '''
        :return: the group's TrainingProgramSyncState, or None if syncraces-new hasn't run for it
        '''
        localinterest = localinterest_query_params()['interest']
        return TrainingProgramSyncState.query.filter_by(interest=localinterest,
                                                        groupname=self.communitygroupname).one_or_none()

    def _latest_event(self):
        '''
        get the race's latest event and its registration window from RunSignup

        :return: dict of TrainingProgramSyncState columns rsu_race_id, rsu_event_id,
            regopens, regcloses and regrefreshed_at
        :raises RsuResponseError: the RunSignup request failed
        :raises ValueError: see latest_event()
        '''
        event_id, regopens, regcloses = latest_event(fetch_race(self.rsu, self.race_id))
        return {'rsu_race_id': self.race_id, 'rsu_event_id': event_id, 'regopens': regopens,
                'regcloses': regcloses, 'regrefreshed_at': _utcnow()}

    def import_group(self, debug=False, debugrequests=False):
        '''
        full sync: add the latest event's registrants to the group, and remove anyone else

        If the latest event has no registrants, e.g., the race was just renewed for the
        next season, the group is emptied. The group's stored latest event and
        registration window are refreshed on the way, if syncraces-new has run for it.

        :return: {'event_id': latest event, 'registrants': how many}
        :raises RsuResponseError: a RunSignup request failed
        :raises ValueError: see latest_event()
        '''
        self.set_logging(debug, debugrequests)
        event = self._latest_event()
        state = self._state()
        if state and not self.dryrun:
            self._store(state, **event)

        self.participants = fetch_registrants(self.rsu, self.race_id, event['rsu_event_id'])
        if not self.participants:
            current_app.logger.info(f'{self.import_group.__qualname__}(): {self.communitygroupname}: race '
                                    f'{self.race_id} latest event {event["rsu_event_id"]} has no registrants, '
                                    f'emptying the group')
        current_app.logger.debug(f'{self.import_group.__qualname__}(): {self.communitygroupname}: syncing '
                                 f'{len(self.participants)} registrants of race {self.race_id} event '
                                 f'{event["rsu_event_id"]}')
        try:
            super().import_group(debug=debug, debugrequests=debugrequests)
        finally:
            # finish_import() releases it, but not if something failed on the way
            lock = getattr(self, 'lock', None)
            if lock is not None and lock.acquired:
                lock.release()
        return {'event_id': event['rsu_event_id'], 'registrants': len(self.participants)}

    def get_users_from_service(self):
        '''
        get the latest event's registrants, for the full sync

        :rtype: dict of participants, indexed by the email to sync, see get_email()
        '''
        participants = self.participants
        self._fetch_email2user()
        self.resolve_emails(participants.values(), DEBUG)
        return {self.get_email(p): p for p in participants.values()}

    def import_new(self, after_registration_id=None):
        '''
        add the latest event's registrants whose registration_id is above the stored one to the group

        The first run for a group has no stored state. It records the event's highest
        registration_id and adds nobody, since the full sync covers existing
        registrants. After that, the event is polled only while its registration is
        open, through REGISTRATION_CLOSE_MARGIN after it closes. The latest event and
        its registration window are refreshed from RunSignup every
        REGISTRATION_REFRESH_EVERY, or if the programs' race has changed.

        Registration ids increase across RunSignup, so the stored one still works when
        the latest event changes, e.g., when the race is renewed.

        Someone left out because they aren't in a group this one requires (#750) is
        checked again by each run until LEFT_OUT_RETRY_FOR after they registered. The
        stored registration_id is kept below theirs until then, so the registrants after
        them are fetched again too, which changes nothing for those already added.

        The caller holds COMMUNITY_LOCKFILE.

        :param after_registration_id: use this instead of the stored registration_id,
            and poll even if registration isn't open, for testing with a dry run or to
            recover from a wrong stored value
        :rtype: dict with counts 'new' (registrations above the stored
            registration_id), 'added', 'invited', 'unchanged', 'excluded' (see
            CommunitySyncManager._add_new_users()), 'retry' (how many of the excluded
            the next run checks again), 'initialized' (the registration_id
            recorded by a first run, else None), 'closed' (True if registration isn't
            open, so the participants weren't polled) and 'failed' (True if RunSignup
            failed and the failure isn't being reported yet)
        :raises RsuResponseError: RunSignup failed on a first run, a dry run,
            an after_registration_id run, or when no run has succeeded for
            RSU_FAILURE_REPORT_AFTER and that hasn't been reported yet
        :raises ValueError: see latest_event()
        '''
        counts = {'new': 0, 'added': 0, 'invited': 0, 'unchanged': 0, 'excluded': 0, 'retry': 0,
                  'initialized': None, 'closed': False, 'failed': False}
        state = self._state()
        manual = self.dryrun or after_registration_id is not None
        after = after_registration_id if after_registration_id is not None else (
            state.last_registration_id if state else None)

        try:
            if (state is None or state.rsu_race_id != self.race_id or state.regrefreshed_at is None
                    or _utcnow() - state.regrefreshed_at >= REGISTRATION_REFRESH_EVERY):
                event = self._latest_event()
            else:
                event = {}
            event_id = event.get('rsu_event_id', state.rsu_event_id if state else None)
            regopens = event.get('regopens', state.regopens if state else None)
            regcloses = event.get('regcloses', state.regcloses if state else None)

            now = datetime.now()   # race local time, the container's TZ
            # a first run always polls, so registrations after it are caught whenever
            # registration opens
            if after is not None and after_registration_id is None and not (
                    regopens and regcloses and regopens <= now <= regcloses + REGISTRATION_CLOSE_MARGIN):
                counts['closed'] = True
            else:
                participants = fetch_registrants(self.rsu, self.race_id, event_id, after_registration_id=after)
        except RsuResponseError as e:
            # manual runs and first runs report every failure
            if manual or state is None:
                raise
            report_rsu_failure(e, state.last_checked_at, state.failure_reported_at, self.import_new.__qualname__,
                               lambda reported_at: self._store(state, failure_reported_at=reported_at))
            counts['failed'] = True
            return counts

        if counts['closed']:
            if not self.dryrun:
                self._store(state, last_checked_at=_utcnow(), failure_reported_at=None, **event)
            return counts

        # kept at the baseline if the highest registration has since been removed
        highest = max(list(participants) + ([after] if after is not None else []), default=0)

        if after is None:
            counts['initialized'] = highest
        else:
            new = [p for p in participants.values() if p['registration_id'] > after]
            if new:
                self._fetch_group_id()
                self._fetch_email2user()
                self.resolve_emails(new, WARNING, seen=self._seen(new, state, now))
                svcusers = {self.get_email(p): p for p in new}
                counts['new'] = len(svcusers)
                self._start_new_import(set(svcusers))
                leftout = self._add_new_users(svcusers.values(), counts)
                retry = [p['registration_id'] for p in leftout
                         if (registered := registration_time(p)) and now - registered < LEFT_OUT_RETRY_FOR]
                counts['retry'] = len(retry)
                if retry:
                    highest = min(retry) - 1

        # a dry run leaves the stored state alone, so it can be repeated
        if not self.dryrun:
            if state is None:
                state = TrainingProgramSyncState(interest=localinterest_query_params()['interest'],
                                                 groupname=self.communitygroupname)
                db.session.add(state)
            self._store(state, last_registration_id=highest, last_checked_at=_utcnow(), failure_reported_at=None,
                        **event)
        return counts

    def _seen(self, participants, state, now):
        '''
        find participants an earlier run already checked, i.e., those fetched again
        because someone was left out, see import_new()

        Registration times are to the minute, so someone who registered in the same
        minute as the last run counts as not seen.

        :param participants: participants from RunSignup
        :param state: TrainingProgramSyncState, or None
        :param now: naive race local time
        :return: set of registration_ids
        '''
        if state is None:
            return set()
        lastrun = (now - (_utcnow() - state.last_checked_at)).replace(second=0, microsecond=0)
        return {p['registration_id'] for p in participants
                if (registered := registration_time(p)) and registered < lastrun}

    def _store(self, state, **values):
        '''
        update the group's sync state and commit

        :param state: TrainingProgramSyncState
        '''
        for name, value in values.items():
            setattr(state, name, value)
        db.session.commit()


def _group_races(interest, groupname=None):
    '''
    get the community groups named by training programs, and their races

    :param interest: interest short name
    :param groupname: only this group, if given
    :return: {group name: {race id, ...}, ...}, sorted by group name; more than one
        race for a group is a setup error
    '''
    g.interest = interest
    localinterest = localinterest_query_params()['interest']
    query = TrainingProgram.query.filter(TrainingProgram.interest == localinterest,
                                         TrainingProgram.communitygroup != None,
                                         TrainingProgram.communitygroup != '')
    if groupname is not None:
        query = query.filter(TrainingProgram.communitygroup == groupname)
    groups = {}
    for program in query.order_by(TrainingProgram.communitygroup).all():
        groups.setdefault(program.communitygroup, set()).add(program.rsu_race_id)
    return groups


def _race_groups(interest):
    '''
    get the community groups named for each race, across every training program

    :param interest: interest short name
    :return: {race id: {group name, ...}, ...}; more than one group for a race is a setup error
    '''
    g.interest = interest
    localinterest = localinterest_query_params()['interest']
    races = {}
    for program in TrainingProgram.query.filter(TrainingProgram.interest == localinterest,
                                                TrainingProgram.communitygroup != None,
                                                TrainingProgram.communitygroup != '').all():
        races.setdefault(program.rsu_race_id, set()).add(program.communitygroup)
    return races


def _check_group_name(groupname):
    '''
    The full sync removes anyone who isn't a registrant, so this keeps a program from
    naming a club, committee or position group, or a training group's moderators group.
    The Training Programs view checks it too, but not for rows saved before the check
    existed

    :raises ValueError: the group's name doesn't start with TRAININGPROGRAM_GROUP_PREFIX,
        or ends with TRAININGPROGRAM_GROUP_MODS_SUFFIX
    '''
    if not groupname.startswith(TRAININGPROGRAM_GROUP_PREFIX):
        raise ValueError(f'training program group {groupname} doesn\'t start with {TRAININGPROGRAM_GROUP_PREFIX}; '
                         f'only a training program group can be synced')
    if groupname.endswith(TRAININGPROGRAM_GROUP_MODS_SUFFIX):
        raise ValueError(f'training program group {groupname} ends with {TRAININGPROGRAM_GROUP_MODS_SUFFIX}; '
                         f'a moderators group can\'t be synced')


def _race_id(groupname, race_ids, race_groups):
    '''
    :param groupname: community group
    :param race_ids: the races named by the group's programs, see _group_races()
    :param race_groups: the groups named for each race, see _race_groups()
    :return: the group's one race id
    :raises ValueError: the group's programs name more than one race, or another
        group's programs name the same race
    '''
    if len(race_ids) != 1:
        raise ValueError(f'training programs naming {groupname} have races {sorted(race_ids)}; they must all '
                         f'have the same race')
    race_id = next(iter(race_ids))
    others = race_groups[race_id] - {groupname}
    if others:
        # every group on the race would get the same registrants, the latest event's
        raise ValueError(f'training programs for race {race_id} name groups {sorted(race_groups[race_id])}; '
                         f'a race can have only one group')
    return race_id


def sync_programs(interest, skipemail=False, dryrun=False, groupname=None, debug=False, debugrequests=False):
    '''
    full sync of every community group named by a training program: add the
    registrants of the race's latest event, remove anyone else

    See TrainingProgramCommunitySyncManager.import_group(). A group that fails,
    including one whose name lacks the train- prefix or ends with -mods, whose
    programs name more than one race or share their race with another group, is logged at ERROR and the rest
    are still synced.

    :param interest: interest short name
    :param skipemail: if True, don't send email for new invites
    :param dryrun: if True, print each Discourse write instead of making it
    :param groupname: only sync this group, if given
    :return: {group name: {'event_id': ..., 'registrants': ...}, ...}, see import_group()
    :raises RuntimeError: a group failed, after trying them all
    '''
    results = {}
    failed = []
    race_groups = _race_groups(interest)
    for group, race_ids in _group_races(interest, groupname).items():
        try:
            _check_group_name(group)
            mgr = TrainingProgramCommunitySyncManager(interest, group, _race_id(group, race_ids, race_groups),
                                                      skipemail, dryrun=dryrun)
            results[group] = mgr.import_group(debug=debug, debugrequests=debugrequests)
        except (RsuResponseError, DiscourseError, ValueError) as e:
            current_app.logger.error(f'sync_programs(): {group}: {e}')
            failed.append(group)
    if failed:
        raise RuntimeError(f'syncraces failed for {", ".join(failed)}, see log')
    return results


def sync_new_registrants(interest, skipemail=False, dryrun=False, groupname=None, after_registration_id=None,
                         debug=False, debugrequests=False):
    '''
    incremental sync of every community group named by a training program: add new registrants

    Holds COMMUNITY_LOCKFILE for the whole run. A group whose RunSignup failure is
    reported (see TrainingProgramCommunitySyncManager.import_new()), whose Discourse
    calls fail, whose name lacks the train- prefix or ends with -mods, or whose
    programs name more than one race or share their race with another group is logged at ERROR, and the rest
    are still synced.

    :param interest: interest short name
    :param skipemail: if True, don't send email for new invites
    :param dryrun: if True, print each Discourse write instead of making it, and leave
        stored state alone
    :param groupname: only sync this group, if given; required with after_registration_id
    :param after_registration_id: see TrainingProgramCommunitySyncManager.import_new()
    :return: {group name: counts, ...}, see import_new()
    :raises RuntimeError: a group failed, after trying them all
    '''
    if after_registration_id is not None and groupname is None:
        raise ValueError('after_registration_id needs groupname')

    results = {}
    failed = []
    lock = InterProcessLock(COMMUNITY_LOCKFILE)
    lock.acquire()
    try:
        race_groups = _race_groups(interest)
        for group, race_ids in _group_races(interest, groupname).items():
            try:
                _check_group_name(group)
                mgr = TrainingProgramCommunitySyncManager(interest, group,
                                                          _race_id(group, race_ids, race_groups),
                                                          skipemail, dryrun=dryrun)
                mgr.set_logging(debug, debugrequests)
                results[group] = mgr.import_new(after_registration_id=after_registration_id)
            except (RsuResponseError, DiscourseError, ValueError) as e:
                current_app.logger.error(f'sync_new_registrants(): {group}: {e}')
                failed.append(group)
    finally:
        lock.release()
    if failed:
        raise RuntimeError(f'syncraces-new failed for {", ".join(failed)}, see log')
    return results
