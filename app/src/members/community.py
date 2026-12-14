"""community helpers
"""

# stdlib
import json
import random
import time
from pathlib import Path

# pypi
from flask import current_app, g
from fluent_discourse import Discourse, DiscourseError
from fasteners import InterProcessLock
from datetime import date, datetime, timedelta, timezone

# Lock/state files below live on the 'community-locks' Docker volume
# (docker-compose.yml), NOT /tmp -- 'app' (web requests, e.g. calendar_feed())
# and 'crond' (cron-fired CLI commands) are separate containers with separate
# filesystems. An earlier version of these paths under /tmp worked for
# coordinating multiple CLI invocations within the crond container (or multiple
# web requests within the app container), but /tmp is never actually shared
# between the two containers -- confirmed as the root cause of a real 429 that
# occurred despite that "working" cross-process fix: a calendar_feed() request
# in 'app' and two cron-fired notify-pending-reviews runs in 'crond' were each
# reading/writing their own container-local /tmp, invisible to each other.
_LOCKS_DIR = Path('/locks')

# shared across all community commands that hit the Discourse API, so concurrent
# commands (not just concurrent runs of the *same* command) can't together exceed
# Discourse's real server-side rate limit, which each process's own in-memory
# _RateLimiter has no way to coordinate against
COMMUNITY_LOCKFILE = str(_LOCKS_DIR / 'communitygroupmanager.lock')

# _RateLimiter's shared state: a JSON list of recent call timestamps, plus its
# own dedicated lock (a short per-call critical section, unlike COMMUNITY_LOCKFILE
# which some but not all community commands hold for their whole duration)
_RATE_LIMIT_STATE_FILE = _LOCKS_DIR / 'discourse_ratelimit_state.json'
_RATE_LIMIT_STATE_LOCKFILE = str(_LOCKS_DIR / 'discourse_ratelimit_state.lock')

# Discourse's confirmed default (config/discourse_defaults.conf,
# max_admin_api_reqs_per_minute = 60) is 60 calls/minute for the admin API key;
# 55 is a 5-call margin below that for a single well-behaved caller, and works
# fine for steady single-threaded use. A real 429 was still observed live under
# a 3-way burst (a calendar_feed() web request overlapping two cron-fired
# notify-pending-reviews runs for different categories, both firing from
# separate cron lines at the same minute) -- traced to the /tmp-not-actually-shared
# issue above, not a flaw in the pacing logic itself or evidence that 55 is too
# close to the real 60/minute limit. Fix the burst at the source (e.g.
# consolidate same-minute cron lines into one multi-category invocation) rather
# than permanently taxing every normal run's throughput by lowering this further.
DISCOURSE_RATE_LIMIT_MAX_CALLS = 55
DISCOURSE_RATE_LIMIT_WINDOW_SECS = 60

# pending invites are renewed by the community sync while the person is still on
# the source list, so the invite is still redeemable when they sign up. Discourse
# only redeems an unexpired invite for the new user's email when the signup email
# is confirmed (EmailToken.confirm -> Invite.redeem_for_existing_user), so an
# expired invite means no group membership until the next sync run.
# Each renewal adds a random 0 to INVITE_EXPIRY_SPREAD_DAYS on top of
# INVITE_EXPIRY_DAYS, so invites renewed in the same run don't all come due
# again together, which would make one sync run do hundreds of renewals.
# Discourse puts no cap on an explicit expires_at; its invite_expiry_days site
# setting only supplies the default when none is given.
INVITE_RENEW_WITHIN_DAYS = 14
INVITE_EXPIRY_DAYS = 182
INVITE_EXPIRY_SPREAD_DAYS = 30

# RsuClubNewMembersCommunitySyncManager (#739) fetches club members this many per
# page, so a run is a single RunSignup call. It sends registered_after_timestamp as
# the last check time minus CLUB_MEMBERS_FILTER_MARGIN to cut down the fetch. The
# filter only reduces what comes back: new members are still picked out on our side
# by membership_id, so if RunSignup stops honoring the filter a run just fetches
# more. The endpoint ignores sort.
CLUB_MEMBERS_PER_PAGE = 2500
CLUB_MEMBERS_FILTER_MARGIN = timedelta(days=1)

# syncclub-new runs every few minutes. A RunSignup failure is logged at ERROR on
# every run, but the command only fails (so cron mails) once there has been no
# successful run for this long, and only once per outage (#757)
RSU_FAILURE_REPORT_AFTER = timedelta(hours=1)

# someone removed from a dependent group is added back if they qualify again within
# this long, see CommunityGroupRemoval (#750)
GROUP_REMOVAL_KEEP = timedelta(days=365)


def normalize_email(email):
    """strip and lowercase an email address from a sync source

    Discourse stores addresses lower case and rejects one with surrounding
    whitespace, which some stored member emails have (#758)
    """
    return (email or '').strip().lower()


def report_rsu_failure(error, last_checked_at, failure_reported_at, caller, mark_reported):
    """handle a RunSignup failure on a routine run of an incremental sync (#757)

    The failure is logged at ERROR. Once no run has succeeded for
    RSU_FAILURE_REPORT_AFTER, and it hasn't been reported yet, it is raised instead,
    so catch_errors exits non-zero and cron mails. A successful run clears the
    stored report time, so the next outage is reported too.

    :param error: RsuResponseError
    :param last_checked_at: naive UTC end of the last successful run
    :param failure_reported_at: naive UTC time this outage was reported, or None
    :param caller: qualname of the caller, for the log
    :param mark_reported: function(reported_at) which stores and commits the naive
        UTC report time, called before the failure is raised
    :raises RsuResponseError: when the failure is reported
    """
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    lastok = last_checked_at.replace(tzinfo=timezone.utc).astimezone()
    msg = f'{error}; last successful run {lastok:%Y-%m-%d %H:%M %Z}'
    if now - last_checked_at < RSU_FAILURE_REPORT_AFTER or failure_reported_at:
        current_app.logger.error(f'{caller}(): {msg}')
        return
    mark_reported(now)
    # catch_errors logs this at ERROR and exits non-zero
    raise RsuResponseError(msg) from error


class _RateLimiter:
    """Sliding-window rate limiter shared across processes via a small state file.

    A purely in-memory, per-process limiter (the original implementation) only
    protects a single process from exceeding the budget within its own lifetime.
    It can't stop two sequential-but-close processes from together exceeding
    Discourse's real server-side limit -- e.g. command B starting right after
    command A releases COMMUNITY_LOCKFILE gets a fresh, empty in-memory limiter
    with no memory of A's calls from moments earlier, bursts ahead assuming a
    full budget, and hits Discourse's real 429 (observed live: fluent_discourse's
    own "Discourse rate limit hit, trying again in N seconds" retry, which is
    the real server-side limit being hit, not this class). Uses time.time()
    (wall clock), not time.monotonic(), since timestamps must be comparable
    across separate process invocations.
    """
    def __init__(self, max_calls, window_secs):
        self.max_calls = max_calls
        self.window_secs = window_secs

    def _read_calls(self) -> list[float]:
        try:
            return json.loads(_RATE_LIMIT_STATE_FILE.read_text())
        except (FileNotFoundError, json.JSONDecodeError):
            return []

    def acquire(self):
        with InterProcessLock(_RATE_LIMIT_STATE_LOCKFILE):
            now = time.time()
            calls = [t for t in self._read_calls() if now - t < self.window_secs]
            if len(calls) >= self.max_calls:
                wait = self.window_secs - (now - calls[0])
                if wait > 0:
                    current_app.logger.debug(
                        f'_RateLimiter.acquire(): throttling {wait:.1f}s '
                        f'({len(calls)}/{self.max_calls} calls in window, shared across processes)'
                    )
                    time.sleep(wait)
                    now = time.time()
                    calls = [t for t in calls if now - t < self.window_secs]
            calls.append(now)
            _RATE_LIMIT_STATE_FILE.write_text(json.dumps(calls))


def make_discourse_client(interest: str, username: str | None = None) -> '_RateLimitedDiscourse':
    """Create a rate-limited fluent_discourse client for the given interest.

    username overrides DISCOURSE_API_INVITE_USERNAME_{INTEREST} when provided,
    e.g. to post as a dedicated bot account rather than the default admin user.
    """
    uinterest = interest.upper()
    try:
        return _RateLimitedDiscourse(
            _Discourse(
                base_url=current_app.config[f'DISCOURSE_API_URL_{uinterest}'],
                username=username or current_app.config[f'DISCOURSE_API_INVITE_USERNAME_{uinterest}'],
                api_key=current_app.config[f'DISCOURSE_API_KEY_{uinterest}'],
                raise_for_rate_limit=False,
            ),
            _RateLimiter(max_calls=DISCOURSE_RATE_LIMIT_MAX_CALLS, window_secs=DISCOURSE_RATE_LIMIT_WINDOW_SECS),
        )
    except KeyError as e:
        raise ValueError(f'Missing Discourse configuration for interest {interest}: {e}')


# wait used when a 429 response gives no usable wait time at all
_DEFAULT_429_WAIT_SECS = 10


class _Discourse(Discourse):
    """fluent_discourse client that tolerates a 429 response without a JSON body.

    fluent_discourse's _wait_for_rate_limit() reads response.json()['extras']['wait_seconds'],
    which is only present on Discourse's own application-level rate limit response. A 429
    with a plain-text or empty body (e.g., a per-IP limit enforced before the request
    reaches the API layer) made it raise JSONDecodeError, crashing the command instead of
    waiting and retrying. This falls back to the Retry-After header, then to a fixed wait.
    """

    def _(self, name):
        # the base class hardcodes Discourse(...) here, which would drop this subclass
        # from every chained segment
        return _Discourse(
            self._base_url,
            self._username,
            self._api_key,
            self._cache + [str(name)],
            self._raise_for_rate_limit,
        )

    def _wait_for_rate_limit(self, response, method, url, data, params):
        wait_seconds = None
        try:
            wait_seconds = int(response.json()['extras']['wait_seconds']) + 1
        except (ValueError, KeyError, TypeError):
            try:
                wait_seconds = int(response.headers.get('Retry-After', '')) + 1
            except ValueError:
                pass
            # log what came back, to identify which layer is returning these
            current_app.logger.warning(
                f'Discourse 429 without JSON wait_seconds: {method} {url}, '
                f'Retry-After={response.headers.get("Retry-After")!r}, '
                f'body={response.text[:200]!r}'
            )
        if wait_seconds is None:
            wait_seconds = _DEFAULT_429_WAIT_SECS
        current_app.logger.warning(f'Discourse rate limit hit, trying again in {wait_seconds} seconds')
        time.sleep(wait_seconds)


class _RateLimitedDiscourse:
    """Transparent proxy around a fluent_discourse client that rate-limits all HTTP calls.

    Intercepts .get()/.post()/.put()/.delete() to acquire a rate-limit token first.
    All other attribute accesses (fluent chain segments) are re-wrapped so the proxy
    follows the entire chain automatically.
    """
    _HTTP_METHODS = frozenset({'get', 'post', 'put', 'delete'})

    def __init__(self, target, rate_limiter):
        object.__setattr__(self, '_target', target)
        object.__setattr__(self, '_rl', rate_limiter)

    def __getattr__(self, name):
        target = object.__getattribute__(self, '_target')
        rl = object.__getattribute__(self, '_rl')
        attr = getattr(target, name)
        if name in self._HTTP_METHODS and callable(attr):
            def _throttled(*args, **kwargs):
                rl.acquire()
                return attr(*args, **kwargs)
            return _throttled
        if callable(attr):
            def _chained(*args, **kwargs):
                result = attr(*args, **kwargs)
                if isinstance(result, (str, int, float, bool, type(None))):
                    return result
                return _RateLimitedDiscourse(result, rl)
            return _chained
        # Non-callable: pass primitives through; wrap everything else (fluent chain objects)
        if isinstance(attr, (str, int, float, bool, type(None))):
            return attr
        return _RateLimitedDiscourse(attr, rl)


class _ReadOnlyDiscourse:
    """Proxy around a fluent_discourse client that refuses every write, for dry runs.

    Allows .get(), and .post() only for Data Explorer query runs
    (admin/plugins/explorer/queries/<id>/run), which are reads despite the verb.
    Any other .post(), and every .put() or .delete(), raises RuntimeError without
    reaching Discourse. This backs up the dry-run checks at each write site, so a
    write added later without its own check still can't go through.
    """

    def __init__(self, target, path=()):
        object.__setattr__(self, '_target', target)
        object.__setattr__(self, '_path', path)

    def _is_query_run(self):
        path = object.__getattribute__(self, '_path')
        return len(path) == 6 and path[:4] == ('admin', 'plugins', 'explorer', 'queries') and path[5] == 'run'

    def __getattr__(self, name):
        target = object.__getattribute__(self, '_target')
        path = object.__getattribute__(self, '_path')
        if name == '_':
            return lambda arg: _ReadOnlyDiscourse(target._(arg), path + (str(arg),))
        if name.startswith('_'):
            raise AttributeError(name)
        if name == 'get' or (name == 'post' and self._is_query_run()):
            return getattr(target, name)
        if name in ('post', 'put', 'delete'):
            def _refuse(*args, **kwargs):
                raise RuntimeError(f'dry run: refused Discourse {name.upper()} {"/".join(path)}')
            return _refuse
        return _ReadOnlyDiscourse(getattr(target, name), path + (name,))

# homegrown
from .sync import SyncManager
from .helpers import get_tags_users, make_runsignup_fluent_client, rsu_get, RsuResponseError
from .model import db, Tag, RsuClubSyncState, CommunityGroupDependency, CommunityGroupRemoval, \
    CommunityGroupLeftOut, localinterest_query_params


def run_query_paged(discourse, query_id, params=None, page_size=1000):
    """Run a Data Explorer query collecting all pages of results.

    :param discourse: rate-limited fluent_discourse client
    :param query_id: Discourse Data Explorer query id
    :param params: extra query params (e.g. an int_list filter) merged into every
                    page's request alongside page_num/page_size
    :param page_size: rows per page; must match the :page_size SQL parameter default
    :returns: (columns, rows) where rows is the combined list across all pages
    """
    # https://meta.discourse.org/t/run-data-explorer-queries-with-the-discourse-api/120063
    columns = []
    rows = []
    page = 0
    base_params = dict(params or {})
    while True:
        query_params = {**base_params, 'page_num': str(page), 'page_size': str(page_size)}
        resp = discourse.admin.plugins.explorer.queries._(query_id).run.post({'params': query_params})
        result_count = resp.get('result_count', 0)
        page_rows = resp.get('rows', [])
        current_app.logger.debug(
            f'run_query_paged(): query {query_id} page {page} '
            f'result_count={result_count} rows={len(page_rows)}'
        )
        if result_count == 0 or not page_rows:
            columns = resp.get('columns', columns)
            break
        columns = resp['columns']
        rows.extend(page_rows)
        if result_count < page_size:
            break
        page += 1
    return columns, rows


def _parse_discourse_time(value):
    """parse a Discourse timestamp (e.g. '2026-07-19T16:31:39.483Z') to an aware datetime

    :param value: timestamp string, or None
    :returns: aware datetime in UTC, or None if value is empty
    """
    if not value:
        return None
    dt = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt

class RsuClubSyncManager(SyncManager):
    """put members into internal group from RunSignup
    
    expects the following to be set in config:
        RSU_KEY
        RSU_SECRET
        RSU_API_REG_TOKEN
        RSU_API_REG_SECRET

    Args:
        clubid (int): RunSignup club id
    """
    
    def __init__(self, clubid):
        """_summary_"""
        self.clubid = clubid

        self.rsu = make_runsignup_fluent_client()
        
    def get_users_from_service(self):
        """get members from RunSignup club, latest event
        
        :rtype: dict of service user records, indexed by email"""
        page = 1
        members = {}
        while True:
            # https://runsignup.com/API/club/:club_id/members/GET
            current_app.logger.debug(f'{self.get_users_from_service.__qualname__}(): retrieving club {self.clubid} members page {page}')
            resp = rsu_get(self.rsu.club._(self.clubid).members.params({'current_members_only': 'T', 'page':page}),
                           f'club {self.clubid} members page {page}')
            pagemembers = resp.pop('club_members', [])
            
            # jump out of loop if we're done
            if not pagemembers:
                break
            
            # collect all the members on this page
            for m in pagemembers:
                members[normalize_email(m['user']['email'])] = m
            
            # next page
            page += 1
            
        return members
    

class CommunitySyncManager(SyncManager):
    """put participants into discourse community group
    
    expects the following to be set in config:
        DISCOURSE_API_URL_<INTEREST>
        DISCOURSE_API_INVITE_USERNAME_<INTEREST>
        DISCOURSE_API_KEY_<INTEREST>
        
    Args:
        interest (str): interest short name
        communitygroupname (str): Discourse community group name
        skipemail (bool): if True, don't send email for new invites
        dryrun (bool): if True, print each Discourse write instead of making it
    """

    def __init__(self, interest, communitygroupname, skipemail, dryrun=False):
        """_summary_

        """
        self.interest = interest
        self.communitygroupname = communitygroupname
        self.skipemail = skipemail
        self.dryrun = dryrun
        # see _load_dependencies()
        self.required_groups = []
        self.dependent_groups = []
        self.requirements = {}
        # see _group_id()
        self._groupids = {}
        self._groupcounts = {}
        self._grouppage = 0
        self._groupsdone = False

        self.discourse = make_discourse_client(interest)
        if dryrun:
            self.discourse = _ReadOnlyDiscourse(self.discourse)
    
    def get_group_key_from_service_user(self, svcuser):
        """get unique key for service user used by internal group
        
        :param svcuser: record from service which contains email
        :rtype: email address
        """
        
        # find email in race participant record and use that as the key
        # if not a current user, return email because there may be a pending invite
        email = self.get_email(svcuser)
        return self.email2user[email]['user_id'] if email in self.email2user else email
    
    def _run_query_paged(self, query_id, params=None, page_size=1000):
        """Run a Data Explorer query collecting all pages of results.

        :param query_id: Discourse Data Explorer query id
        :param params: extra query params, see run_query_paged()
        :param page_size: rows per page; must match the :page_size SQL parameter default
        :returns: (columns, rows) where rows is the combined list across all pages
        """
        return run_query_paged(self.discourse, query_id, params=params, page_size=page_size)

    def _skip_for_dryrun(self, description, groupname=None):
        """in dry-run mode, print the Discourse write that would be made

        :param description: what the write would do
        :param groupname: group the write is for, default self.communitygroupname
        :rtype: bool, True if the write should be skipped
        """
        if self.dryrun:
            print(f'  [DRY RUN] {groupname or self.communitygroupname}: {description}')
        return self.dryrun

    def _invite_needs_renewal(self, invite):
        """check whether an invite has expired or will expire soon

        :param invite: invite record from self.invites
        :rtype: bool
        """
        expires_at = invite.get('expires_at')
        if not expires_at:
            return False
        return expires_at < self.now + timedelta(days=INVITE_RENEW_WITHIN_DAYS)

    def _new_expires_at(self):
        """expiration for a new or renewed invite

        :rtype: aware datetime, INVITE_EXPIRY_DAYS plus a random 0 to
            INVITE_EXPIRY_SPREAD_DAYS from now
        """
        return self.now + timedelta(days=INVITE_EXPIRY_DAYS + random.uniform(0, INVITE_EXPIRY_SPREAD_DAYS))

    def _update_invite(self, invite, group_ids, renew, caller, groupname=None):
        """update an existing invite's groups, and optionally renew its expiration

        :param invite: invite record from self.invites
        :param group_ids: complete list of group ids the invite should target
        :param renew: True to push the expiration out, see _new_expires_at()
        :param caller: qualname of calling method, for logging
        :param groupname: group the update is for, for a dry run's output, default
            self.communitygroupname
        """
        email = invite['email']
        body = {
            'email': email,
            'group_ids': ','.join([str(g) for g in group_ids]),
            'skip_email': True,
        }
        if renew:
            expires_at = self._new_expires_at()
            body['expires_at'] = expires_at.isoformat()
        current_app.logger.debug(f'{caller}(): updating Discourse invite for email {email} '
                                 f'group_ids {body["group_ids"]}'
                                 + (f' expires_at {body["expires_at"]}' if renew else ''))
        if self._skip_for_dryrun(f'update invite {invite["id"]} for {email}: group_ids {body["group_ids"]}'
                                 + (f', expires_at {invite["expires_at"].isoformat()} -> {body["expires_at"]}'
                                    if renew else ''), groupname):
            return
        # interface reverse engineered from Discourse web app
        try:
            self.discourse.invites._(invite['id']).put(body)
        except DiscourseError as e:
            current_app.logger.error(f'{caller}(): error updating Discourse invite for email {email}: {e}')
            return
        if renew:
            invite['expires_at'] = expires_at

    def start_import(self):
        """runtime start for import from Community perspective

        """
        # interprocess lock to prevent multiple imports at once
        self.lock = InterProcessLock(COMMUNITY_LOCKFILE)
        self.lock.acquire()

        self._init_changes()
        self._fetch_users()
        self._fetch_group_id()
        self._fetch_invites()
        self._load_dependencies()

        super().start_import()

    def _init_changes(self):
        """sets to track users to add/remove, applied by _apply_changes()"""
        self.add_userids = set()
        self.remove_userids = set()
        self.remove_group_invites = set()
        # emails left out by _meets_requirements(), saved by _record_left_out()
        self.left_out = set()

    def _fetch_users(self):
        """fetch every Discourse user into self.id2users, indexed by user id"""
        # https://docs.discourse.org/#tag/Admin/operation/adminListUsers
        page = 1
        userrows = []
        while True:
            resp = self.discourse.admin.users.json.get({'page': page})
            if not resp:
                break
            userrows.extend(resp)
            page += 1
        self.id2users = {row['id']: row for row in userrows}

    def _fetch_group_id(self):
        """look up the id of self.communitygroupname, saved in self.communitygroupid"""
        self.communitygroupid = self._group_id(self.communitygroupname)
        current_app.logger.debug(f'{self.start_import.__qualname__}(): community group {self.communitygroupname} has id {self.communitygroupid}')

    def _group_id(self, groupname):
        """look up a community group's id

        Group list pages are fetched only until the group is found, and kept for the
        next lookup.

        :param groupname: community group name
        :rtype: int
        :raises ValueError: no such group
        """
        # https://docs.discourse.org/#tag/Groups/operation/listGroups
        while groupname not in self._groupids and not self._groupsdone:
            resp = self.discourse.groups.json.get({'page': self._grouppage})
            page_groups = resp.get('groups', [])
            # stop on an empty page, or on a page with nothing new, in case the
            # endpoint ever ignores page
            if not page_groups or all(grp['name'] in self._groupids for grp in page_groups):
                self._groupsdone = True
                break
            for grp in page_groups:
                self._groupids[grp['name']] = grp['id']
                self._groupcounts[grp['name']] = grp.get('user_count') or 0
            self._grouppage += 1
        if groupname not in self._groupids:
            raise ValueError(f'{self._group_id.__qualname__}(): community group {groupname} not found in Discourse')
        return self._groupids[groupname]

    def _load_dependencies(self):
        """look up the community group dependencies for this group (#750)

        Sets self.required_groups, the groups whose members (or people invited to them)
        alone may be in this group, and self.dependent_groups, the groups which require
        this group. See CommunityGroupDependency. self.requirements has every dependent
        group's set of required groups.
        """
        g.interest = self.interest
        localinterest = localinterest_query_params()['interest']
        dependencies = CommunityGroupDependency.query.filter_by(interest=localinterest).all()
        self.requirements = {}
        for dependency in dependencies:
            for dep in dependency.dependents:
                self.requirements.setdefault(dep.groupname, set()).add(dependency.requiredgroup)
        self.required_groups = sorted(d.requiredgroup for d in dependencies
                                      if any(dep.groupname == self.communitygroupname for dep in d.dependents))
        self.dependent_groups = sorted({dep.groupname for d in dependencies
                                        if d.requiredgroup == self.communitygroupname for dep in d.dependents})
        if self.required_groups or self.dependent_groups:
            current_app.logger.debug(f'{self._load_dependencies.__qualname__}(): {self.communitygroupname} requires '
                                     f'{self.required_groups}, required by {self.dependent_groups}')

    def _fetch_group_member_ids(self, groupname):
        """get the user ids of a community group's members

        Uses a Data Explorer query, since the group members endpoint returns 50 per call.

        :param groupname: community group name
        :rtype: set of user ids
        :raises ValueError: the query isn't configured, the group doesn't exist, or the
            query returned nobody for a group which has members. An empty result for a
            required group would remove everyone from the groups which depend on it
        """
        query_id = current_app.config.get('DISCOURSE_API_GROUP_MEMBERS_QUERY_FSRC')
        if query_id is None:
            raise ValueError(f'{self._fetch_group_member_ids.__qualname__}(): DISCOURSE_API_GROUP_MEMBERS_QUERY_FSRC '
                             f'must be configured for community group dependencies')
        # https://meta.discourse.org/t/run-data-explorer-queries-with-the-discourse-api/120063
        columns, rows = self._run_query_paged(query_id, params={'group_id': str(self._group_id(groupname))})
        if not rows:
            if self._groupcounts[groupname]:
                raise ValueError(f'{self._fetch_group_member_ids.__qualname__}(): group members query {query_id} '
                                 f'returned nobody for {groupname}, which has {self._groupcounts[groupname]} members')
            return set()
        ndx = columns.index('user_id')
        return {row[ndx] for row in rows}

    def _meets_requirements(self, svcuser, account_in_group):
        """check a service user against this group's required groups (#750)

        A service user meets a requirement if their email is on an account in the
        required group, or, if it's on no account, if their pending invite includes the
        required group. One who doesn't is logged, and in a dry run printed, and their
        email is added to self.left_out, see _record_left_out().

        :param svcuser: service user record
        :param account_in_group: function(userid, groupname) returning whether the
            account is a member of the group
        :rtype: bool
        """
        email = self.get_email(svcuser)
        missing = []
        for required in self.required_groups:
            if email in self.email2user:
                ok = account_in_group(self.email2user[email]['user_id'], required)
            else:
                invite = self.invites.get(email)
                ok = invite is not None and self._group_id(required) in self.invitegroups.get(invite['id'], [])
            if not ok:
                missing.append(required)
        if missing:
            self.left_out.add(email)
            current_app.logger.info(f'{self._meets_requirements.__qualname__}(): {self.communitygroupname}: {email} '
                                    f'left out, not in {", ".join(missing)}')
            if self.dryrun:
                print(f'  [DRY RUN] {self.communitygroupname}: leave out {email}, not in {", ".join(missing)}')
        return not missing

    def filter_service_users(self, svcusers):
        """for a full sync, drop service users who don't meet this group's required groups (#750)

        import_group() then removes any of them who are already in the group.

        :param svcusers: dict of service user records
        :rtype: dict of the service user records to keep
        """
        if not self.required_groups:
            return svcusers
        members = {required: self._fetch_group_member_ids(required) for required in self.required_groups}
        return {key: svcuser for key, svcuser in svcusers.items()
                if self._meets_requirements(svcuser, lambda userid, required: userid in members[required])}

    def _fetch_invites(self):
        """fetch pending invites into self.invites (indexed by email) and their
        group ids into self.invitegroups (indexed by invite id)"""
        # https://meta.discourse.org/t/run-data-explorer-queries-with-the-discourse-api/120063
        columns, rows = self._run_query_paged(current_app.config['DISCOURSE_API_INVITES_QUERY_FSRC'])
        inviterows = [dict(zip(columns, row)) for row in rows]
        # only save active invites targeted to specific email addresses which have not been redeemed
        self.invites = {row['email']: row for row in inviterows if not row['deleted_at'] and not row['invalidated_at']
                        and row['email']
                        and row['redemption_count']==0}
        # expired invites are kept too, so they can be renewed rather than duplicated
        for invite in self.invites.values():
            invite['expires_at'] = _parse_discourse_time(invite.get('expires_at'))
        self.now = datetime.now(timezone.utc)

        columns, rows = self._run_query_paged(current_app.config['DISCOURSE_API_INVITE_GROUPS_QUERY_FSRC'])
        invitegrouprows = [dict(zip(columns, row)) for row in rows]
        # create list of group ids by invite id
        self.invitegroups = {}
        for row in invitegrouprows:
            self.invitegroups.setdefault(row['invite_id'], [])
            self.invitegroups[row['invite_id']].append(row['group_id'])

    def _fetch_email2user(self):
        """fetch every Discourse account email (primary and secondary) into
        self.email2user, indexed by email"""
        # https://meta.discourse.org/t/run-data-explorer-queries-with-the-discourse-api/120063
        columns, rows = self._run_query_paged(current_app.config['DISCOURSE_API_USER_EMAIL_QUERY_FSRC'])
        emailrows = [dict(zip(columns, row)) for row in rows]
        self.email2user = {row['email']: row for row in emailrows}

    def get_users_from_group(self):
        """get users from discourse community group

        :rtype: dict of group user records indexed by user_id / invite records indexed by email
        """
        # a subclass may have fetched it already in get_users_from_service(), to pick
        # each service user's email (community_races)
        if getattr(self, 'email2user', None) is None:
            self._fetch_email2user()

        # https://docs.discourse.org/#tag/Groups/operation/listGroupMembers
        all_members = []
        offset = 0
        while True:
            groupmembers = self.discourse.groups._(self.communitygroupname).members.json.get(
                {'offset': offset, 'order': '', 'asc': 'true', 'filter': ''}
            )
            page = groupmembers.get('members', [])
            all_members.extend(page)
            meta = groupmembers.get('meta', {})
            current_app.logger.debug(
                f'{self.get_users_from_group.__qualname__}(): group {self.communitygroupname} '
                f'offset={offset} fetched={len(page)} total={meta.get("total")}'
            )
            if len(all_members) >= meta.get('total', len(all_members)) or not page:
                break
            offset += meta.get('limit', 50)

        groupusers = {}
        nusers = 0
        ninvites = 0
        for member in all_members:
            userid = member['id']
            user = self.id2users.get(userid)
            if not user:
                current_app.logger.error(f'{self.get_users_from_group.__qualname__}(): user id {userid} in group {self.communitygroupname} not found in user list')
                continue
            groupusers[userid] = user
            nusers += 1
        # kept separately because import_group() pops matched entries from groupusers
        self.group_userids = set(groupusers)
        # every member, including any left out of groupusers above, for _cleanup_dependents()
        self.group_member_ids = {member['id'] for member in all_members}

        # include invites targeted for our group
        for invite in self.invites.values():
            invitegroups = self.invitegroups.get(invite['id'], [])
            if invitegroups and self.communitygroupid in invitegroups:
                groupusers[invite['email']] = invite
                ninvites += 1
                
        current_app.logger.debug(f'{self.get_users_from_group.__qualname__}(): found {len(groupusers)} ({nusers} users, {ninvites} invites) for community group {self.communitygroupname}')

        return groupusers

    def remove_user_from_group(self, groupuserkey):
        """remove user from internal group
        
        :param groupuserkey: userid for user
        """
        # by adding this here, the user will be removed from the group in finish_import
        # note that groupuserkey will be integer for existing user, and email address for invite
        if type(groupuserkey) is int:
            self.remove_userids.add(groupuserkey)
        else:
            self.remove_group_invites.add(groupuserkey)
        current_app.logger.debug(f'{self.remove_user_from_group.__qualname__}(): removed user id {groupuserkey} from group {self.communitygroupname}')
        
    def finish_import(self):
        """finalize import process"""
        try:
            added, _ = self._apply_changes()
            if not self.dryrun:
                self._purge_removals()
                self._record_left_out(replace=True)
            # anyone this run couldn't add to this group doesn't qualify for a restore yet
            self._cleanup_dependents(failed_userids=set() if self.dryrun else self.add_userids - added)

        finally:
            # release interprocess lock to prevent multiple imports at once
            self.lock.release()

    def _cleanup_dependents(self, failed_userids=frozenset()):
        """remove people who aren't in this group after the run from the groups which require it (#750)

        Checks every member of each dependent group, not just those this run removed,
        so it also catches people added by hand, earlier drift, and dependent groups
        with no sync of their own. A pending invite which carries a dependent group but
        not this group has the dependent group taken off, or is deleted if no groups
        remain.

        Called after _apply_changes(). This group's membership comes from the run itself,
        not from Discourse, so a dry run reports the same cleanup a real run makes: its
        members less those removed plus those added, and its invites as tracked in
        self.invitegroups, which add_user_to_group() and _apply_changes() keep up to
        date, also in a dry run.

        Each account removed is remembered, and added back once it qualifies again, see
        _record_removals() and _restore_members().

        :param failed_userids: user ids this run failed to add to this group
        """
        if not self.dependent_groups:
            return
        member_ids = (self.group_member_ids - self.remove_userids) | self.add_userids
        for groupname in self.dependent_groups:
            try:
                groupid = self._group_id(groupname)
                dependent_ids = self._fetch_group_member_ids(groupname)
                remove_userids = dependent_ids - member_ids
            except (DiscourseError, ValueError) as e:
                current_app.logger.error(f'{self._cleanup_dependents.__qualname__}(): {groupname} not checked '
                                         f'against {self.communitygroupname}: {e}')
                continue
            for userid in sorted(remove_userids):
                if userid not in self.id2users:
                    current_app.logger.error(f'{self._cleanup_dependents.__qualname__}(): user id {userid} in group '
                                             f'{groupname} not found in user list, not removed')
                    continue
                current_app.logger.info(f'{self._cleanup_dependents.__qualname__}(): removing '
                                        f'{self.id2users[userid]["username"]} from {groupname}, not in '
                                        f'{self.communitygroupname}')
            remove_userids = {userid for userid in remove_userids if userid in self.id2users}
            remove_invites = set()
            for email, invite in self.invites.items():
                groupids = self.invitegroups.get(invite['id'], [])
                if groupid in groupids and self.communitygroupid not in groupids:
                    current_app.logger.info(f'{self._cleanup_dependents.__qualname__}(): removing {groupname} from '
                                            f'the invite for {email}, not invited to {self.communitygroupname}')
                    remove_invites.add(email)
            _, removed = self._apply_changes(groupname=groupname, groupid=groupid, add_userids=set(),
                                             remove_userids=remove_userids, remove_group_invites=remove_invites)
            self._record_removals(groupname, removed)
            try:
                self._restore_members(groupname, groupid, dependent_ids, member_ids - failed_userids)
            except (DiscourseError, ValueError) as e:
                current_app.logger.error(f'{self._cleanup_dependents.__qualname__}(): {groupname} not checked '
                                         f'for members to add back: {e}')

    def _removals(self, **filters):
        """get this interest's removal records (#750)

        :param filters: CommunityGroupRemoval attributes to match
        :rtype: list of CommunityGroupRemoval
        """
        g.interest = self.interest
        localinterest = localinterest_query_params()['interest']
        return CommunityGroupRemoval.query.filter_by(interest=localinterest, **filters).all()

    def _purge_removals(self):
        """delete removal records which mustn't lead to a restore (#750)

        These are the records for this group, since a group with its own sync gets its
        members from that sync, for groups which no longer depend on another, and those
        older than GROUP_REMOVAL_KEEP.
        """
        # end the transaction open since the run started, which can be minutes, to see
        # records a super admin deleted in the meantime
        db.session.commit()
        oldest = date.today() - GROUP_REMOVAL_KEEP
        for removal in self._removals():
            if (removal.groupname == self.communitygroupname or removal.groupname not in self.requirements
                    or removal.removed_on < oldest):
                current_app.logger.info(f'{self._purge_removals.__qualname__}(): forgetting {removal.username} '
                                        f'was removed from {removal.groupname} on {removal.removed_on}')
                db.session.delete(removal)
        db.session.commit()

    def _record_left_out(self, replace):
        """save the emails this run left out of the group, for syncemails (#742)

        See CommunityGroupLeftOut.

        :param replace: True for a full sync, which checks everyone, to delete the
            group's other entries
        """
        g.interest = self.interest
        localinterest = localinterest_query_params()['interest']
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        entries = {entry.email: entry for entry in CommunityGroupLeftOut.query.filter_by(
            interest=localinterest, groupname=self.communitygroupname).all()}
        for email in self.left_out:
            entry = entries.pop(email, None)
            if not entry:
                entry = CommunityGroupLeftOut(interest=localinterest, groupname=self.communitygroupname, email=email)
                db.session.add(entry)
            entry.updated_at = now
        if replace:
            for entry in entries.values():
                db.session.delete(entry)
        db.session.commit()

    def _record_removals(self, groupname, userids):
        """remember accounts removed from a dependent group, for _restore_members() (#750)

        :param groupname: dependent group
        :param userids: user ids which were removed, empty in a dry run
        """
        if not userids:
            return
        g.interest = self.interest
        localinterest = localinterest_query_params()['interest']
        # someone added back by hand and removed again already has a record
        removals = {removal.community_user_id: removal for removal in self._removals(groupname=groupname)}
        for userid in userids:
            removal = removals.get(userid)
            if not removal:
                removal = CommunityGroupRemoval(interest=localinterest, groupname=groupname, community_user_id=userid)
                db.session.add(removal)
            removal.requiredgroup = self.communitygroupname
            removal.username = self.id2users[userid]['username']
            removal.removed_on = date.today()
        db.session.commit()

    def _restore_members(self, groupname, groupid, dependent_ids, member_ids):
        """add accounts removed earlier back to a dependent group, if they qualify again (#750)

        An account must be in every group the dependent group requires. Its record is
        deleted once it's back in the group. If the add fails the record is kept, so the
        next run tries again.

        :param groupname: dependent group
        :param groupid: dependent group's id
        :param dependent_ids: user ids in the dependent group before this run's cleanup
        :param member_ids: user ids in this group
        """
        # a dry run doesn't purge the old records
        oldest = date.today() - GROUP_REMOVAL_KEEP
        removals = {removal.community_user_id: removal for removal in self._removals(groupname=groupname)
                    if removal.community_user_id in member_ids and removal.removed_on >= oldest}
        qualified = set(removals)
        for required in self.requirements[groupname] - {self.communitygroupname}:
            if not qualified:
                break
            qualified &= self._fetch_group_member_ids(required)

        restore = set()
        for userid in qualified - dependent_ids:
            if userid in self.id2users:
                restore.add(userid)
            else:
                current_app.logger.error(f'{self._restore_members.__qualname__}(): user id {userid} not found in user '
                                         f'list, not added back to {groupname}')
        if not qualified:
            return

        if self.dryrun:
            if restore:
                self._skip_for_dryrun(f'restore users {sorted(self.id2users[uid]["username"] for uid in restore)}',
                                      groupname)
            return

        added, _ = self._apply_changes(groupname=groupname, groupid=groupid, add_userids=restore,
                                       remove_userids=set(), remove_group_invites=set())
        for userid in added:
            current_app.logger.info(f'{self._restore_members.__qualname__}(): added '
                                    f'{self.id2users[userid]["username"]} back to {groupname}')
        # including any already back in the group, e.g., added by hand
        for userid in added | (qualified & dependent_ids):
            db.session.delete(removals[userid])
        db.session.commit()

    def _apply_changes(self, groupname=None, groupid=None, add_userids=None, remove_userids=None,
                       remove_group_invites=None):
        """make the Discourse writes collected in add_userids, remove_userids and
        remove_group_invites

        Each argument defaults to this group's, e.g., self.communitygroupname and
        self.add_userids. _cleanup_dependents() passes a dependent group's.

        :param groupname: group name
        :param groupid: group id
        :param add_userids: user ids to add to the group
        :param remove_userids: user ids to remove from the group
        :param remove_group_invites: emails of pending invites to take the group off
        :rtype: (added, removed), the sets of user ids which were added and removed. A
            write which fails is logged and left out, and both are empty in a dry run
        """
        added, removed = set(), set()
        groupname = groupname or self.communitygroupname
        groupid = groupid or self.communitygroupid
        add_userids = self.add_userids if add_userids is None else add_userids
        remove_userids = self.remove_userids if remove_userids is None else remove_userids
        remove_group_invites = self.remove_group_invites if remove_group_invites is None else remove_group_invites

        # add users to group
        if add_userids and not self._skip_for_dryrun(
                f'add users {sorted(self.id2users[uid]["username"] for uid in add_userids)}', groupname):
            current_app.logger.debug(f'{self.finish_import.__qualname__}(): adding users {add_userids} to group {groupname}')
            try:
                # https://docs.discourse.org/#tag/Groups/operation/addGroupMembers
                self.discourse.groups._(groupid).members.json.put({
                    'usernames': ','.join([self.id2users[uid]['username'] for uid in list(add_userids)])
                })
                added = set(add_userids)
            except DiscourseError as e:
                current_app.logger.error(f'{self.finish_import.__qualname__}(): error adding users to group {groupname}: {e}')

        # remove users from group
        if remove_userids and not self._skip_for_dryrun(
                f'remove users {sorted(self.id2users[uid]["username"] for uid in remove_userids)}', groupname):
            current_app.logger.debug(f'{self.finish_import.__qualname__}(): removing users {remove_userids} from group {groupname}')
            try:
                # https://docs.discourse.org/#tag/Groups/operation/removeGroupMembers
                self.discourse.groups._(groupid).members.json.delete({
                    'usernames': ','.join([self.id2users[uid]['username'] for uid in list(remove_userids)])
                })
                removed = set(remove_userids)
            except DiscourseError as e:
                current_app.logger.error(f'{self.finish_import.__qualname__}(): error removing users from group {groupname}: {e}')
        
        # remove group from invites
        if remove_group_invites:
            current_app.logger.debug(f'{self.finish_import.__qualname__}(): removing group {groupname} from invites {remove_group_invites}')
            for email in remove_group_invites:
                invite = self.invites[email]
                invite_id = invite['id']
                email = invite['email']
                invite_group_ids = self.invitegroups[invite_id]

                # remove this group from the invite
                invite_group_ids.remove(groupid)

                # still have other groups, so update invite. An expired invite is
                # updated rather than deleted, so the other groups' syncs renew it
                # instead of creating a new invite, which might send an email
                if len(invite_group_ids) != 0:
                    current_app.logger.debug(f'{self.finish_import.__qualname__}(): removing '
                                             f'group {groupname} from Discourse invite for email {email}')
                    self._update_invite(invite, invite_group_ids, renew=False,
                                        caller=self.finish_import.__qualname__, groupname=groupname)

                # no other groups, so delete invite
                else:
                    current_app.logger.debug(f'{self.finish_import.__qualname__}(): deleting Discourse invite for email {email} since no more groups remain')
                    if self._skip_for_dryrun(f'delete invite {invite_id} for {email}', groupname):
                        continue
                    try:
                        self.discourse.invites.json.delete({'id': invite_id})
                    except DiscourseError as e:
                        current_app.logger.error(f'{self.finish_import.__qualname__}(): error deleting Discourse invite for email {email}: {e}')
                # TODO: do we need to update our local invite tracking info?

        return added, removed

    def _start_new_import(self, emails):
        """fetch the Discourse state needed to add the given emails to the group

        For an incremental sync, which only adds (RsuClubNewMembersCommunitySyncManager,
        community_races). Unlike start_import(), it doesn't fetch every user or take the
        lock. self.email2user is fetched here unless the caller already has it.

        :param emails: set of emails of new service users, from get_email()
        """
        self._init_changes()
        self._load_dependencies()
        self.id2users = {}
        self.now = datetime.now(timezone.utc)
        if getattr(self, 'communitygroupid', None) is None:
            self._fetch_group_id()
        if getattr(self, 'email2user', None) is None:
            self._fetch_email2user()

        # the invite queries return every pending invite, so skip them when every new
        # user already has an account
        if any(email not in self.email2user for email in emails):
            self._fetch_invites()
        else:
            self.invites = {}
            self.invitegroups = {}

        # the admin user record carries the account's groups, so one call per account
        # gives both the username add_user_to_group() needs and whether the account is
        # already in the group. A failed lookup is left out of id2users, and
        # add_user_to_group() retries it and logs the error
        self.group_userids = set()
        for userid in {self.email2user[email]['user_id'] for email in emails if email in self.email2user}:
            try:
                # https://docs.discourse.org/#tag/Users/operation/adminGetUser
                user = self.discourse.admin.users._(userid).json.get({})
            except DiscourseError as e:
                current_app.logger.debug(f'{self._start_new_import.__qualname__}(): user id {userid} lookup failed: {e}')
                continue
            self.id2users[userid] = user
            if any(grp.get('id') == self.communitygroupid for grp in user.get('groups', [])):
                self.group_userids.add(userid)

    def _add_new_users(self, svcusers, counts):
        """add new service users to the group, after _start_new_import(), and make the writes

        A new user who doesn't meet this group's required groups is left out (#750). The
        account check uses the groups on the account records _start_new_import()
        fetched, so it needs no group member query. Retrying someone left out is up to
        the caller, see TrainingProgramCommunitySyncManager.import_new(); the next full
        sync adds them once they qualify.

        :param svcusers: service user records, one per email
        :param counts: dict whose 'added' (accounts added to the group), 'invited'
            (invites created or given this group), 'unchanged' (already in the group
            or already invited to it) and 'excluded' (left out, not in a required group)
            are incremented
        :return: list of the service user records left out
        """
        svcusers = list(svcusers)
        leftout = []
        if self.required_groups:
            def account_in_group(userid, required):
                # a failed account lookup is left out, see _start_new_import()
                user = self.id2users.get(userid)
                return user is not None and any(grp.get('id') == self._group_id(required)
                                                for grp in user.get('groups', []))
            kept = []
            for svcuser in svcusers:
                (kept if self._meets_requirements(svcuser, account_in_group) else leftout).append(svcuser)
            counts['excluded'] += len(leftout)
            svcusers = kept
            if leftout and not self.dryrun:
                self._record_left_out(replace=False)

        for svcuser in svcusers:
            groupuserkey = self.get_group_key_from_service_user(svcuser)
            if type(groupuserkey) is int:
                if groupuserkey in self.group_userids or groupuserkey in self.add_userids:
                    counts['unchanged'] += 1
                else:
                    counts['added'] += 1
            else:
                invite = self.invites.get(groupuserkey)
                if invite and self.communitygroupid in self.invitegroups.get(invite['id'], []):
                    counts['unchanged'] += 1
                else:
                    counts['invited'] += 1
            self.add_user_to_group(svcuser, groupuserkey)
        self._apply_changes()
        return leftout

    def add_user_to_group(self, svcuser, groupuserkey):
        """add user to internal group

        Args:
            svcuser: user record from service, which includes email
            groupuserkey (discourse user): userid from Discourse, or email address if no user yet
        """
        # if user exists in Discourse
        if groupuserkey and type(groupuserkey) is int:
            # two service records can match one Discourse account, e.g. a parent's and
            # a junior's memberships whose emails are both on the parent's account. The
            # first match pops the account from groupusers, so the second lands here
            # even though the account is already in the group. The incremental sync
            # (RsuClubNewMembersCommunitySyncManager) gets here for every new member
            # whose account is already in the group
            if groupuserkey in self.group_userids:
                current_app.logger.debug(f'{self.add_user_to_group.__qualname__}(): user id {groupuserkey} already in '
                                         f'group {self.communitygroupname}, not adding again')
                return
            # an account created after start_import() fetched the user list (e.g. a
            # member signing up while this run is throttled) is in the email lookup
            # but not in id2users; fetch it so finish_import() has its username
            if groupuserkey not in self.id2users:
                try:
                    # https://docs.discourse.org/#tag/Users/operation/adminGetUser
                    self.id2users[groupuserkey] = self.discourse.admin.users._(groupuserkey).json.get({})
                except DiscourseError as e:
                    current_app.logger.error(f'{self.add_user_to_group.__qualname__}(): user id {groupuserkey} not in '
                                             f'user list and lookup failed, not adding to group {self.communitygroupname}: {e}')
                    return
            # by adding this here, the user will be added to the group in finish_import
            self.add_userids.add(groupuserkey)
            current_app.logger.debug(f'{self.add_user_to_group.__qualname__}(): added user id {groupuserkey} to group {self.communitygroupname}')
            
        # if user does not exist in Discourse yet
        # send an invite request if it hasn't already been sent
        else:
            email = self.get_email(svcuser)
            
            # handle if invite has already been sent
            if email in self.invites:
                # check what groups this invite is for -- if it's already for our group, skip
                invite = self.invites[email]
                invite_id = invite['id']
                invite_group_ids = self.invitegroups.get(invite_id, [])
    
                # add this group to the invite if it's not already there, and renew
                # it in the same call if it has expired or will expire soon
                renew = self._invite_needs_renewal(invite)
                if self.communitygroupid not in invite_group_ids or renew:
                    if self.communitygroupid not in invite_group_ids:
                        invite_group_ids.append(self.communitygroupid)
                        self.invitegroups[invite_id] = invite_group_ids
                    self._update_invite(invite, invite_group_ids, renew=renew,
                                        caller=self.add_user_to_group.__qualname__)

            # invite user if no invite exists; only send email if requested
            else:
                current_app.logger.debug(f'{self.add_user_to_group.__qualname__}(): creating Discourse invite for email {email} to join group {self.communitygroupname}')
                if self._skip_for_dryrun(f'create invite for {email}'
                                         + (', no email' if self.skipemail else ', sending email')):
                    return
                try:
                    self.discourse.invites.json.post({
                        'email': email,
                        'group_ids': self.communitygroupid,
                        'skip_email': self.skipemail,
                        # same expiration rule as renewals, rather than Discourse's invite_expiry_days default
                        'expires_at': self._new_expires_at().isoformat(),
                    })
                except DiscourseError as e:
                    current_app.logger.error(f'{self.add_user_to_group.__qualname__}(): error creating Discourse invite for email {email}: {e}')
                # TODO: do we need to update our local invite tracking info?

    def check_update_user_in_group(self, svcuser, groupuser):
        """this is called when the user is found in the group already. Nothing
        needs to be updated for an existing Discourse user, but a pending invite
        targeting the group is renewed if it has expired or will expire soon.

        Args:
            svcuser: user record from service, which includes email
            groupuser (discourse user): user record from Discourse, or invite record
        """
        # groupuser is an invite if get_users_from_group() took it from self.invites
        email = groupuser.get('email')
        if self.invites.get(email) is groupuser and self._invite_needs_renewal(groupuser):
            self._update_invite(groupuser, self.invitegroups[groupuser['id']], renew=True,
                                caller=self.check_update_user_in_group.__qualname__)
        super().check_update_user_in_group(svcuser, groupuser)
    

class RsuUserCommunitySyncManager(CommunitySyncManager):
    """puts users from RunSignup into discourse community group
    
    RunSignup user records are expected to have 'user' dict with 'email' key
    """

    def get_email(self, svcuser):
        """get email from service user record
        
        :param svcuser: record from service which contains email
        
        :rtype: email address (stripped, lower case)
        """
        return normalize_email(svcuser['user']['email'])
    

class DbTagCommunitySyncManager(CommunitySyncManager):
    """puts users associated with a position tag into discourse community group
    
    Args:
        interest (str): interest short name
        tagname (str): tag name to filter users by
        communitygroupname (str): Discourse community group name
    """

    def __init__(self, interest, tagname, communitygroupname, skipemail, dryrun=False):
        """set up for tag-based user retrieval"""
        self.tagname = tagname
        g.interest = interest
        CommunitySyncManager.__init__(self, interest, communitygroupname, skipemail, dryrun)
        
    def get_email(self, svcuser):
        """get email from service user record
        
        :param svcuser: record from service which contains email
        
        :rtype: email address (stripped, lower case)
        """
        return normalize_email(svcuser.email)

    def get_users_from_service(self):
        """get users associated with a position tag from the database
        
        :rtype: dict of LocalUser records, indexed by email"""
        tag = Tag.query.filter_by(tag=self.tagname, **localinterest_query_params()).one()
        tags = [tag]
        dbusers = set()
        ondate = date.today()

        get_tags_users(tags, dbusers, ondate)
        users = {normalize_email(user.email): user for user in dbusers}
        current_app.logger.debug(f'{self.get_users_from_service.__qualname__}(): found {len(users)} users associated with tag "{self.tagname}"')
        
        return users


class RsuClubCommunitySyncManager(RsuClubSyncManager, RsuUserCommunitySyncManager):
    """put participants into discourse community group from RunSignup race"""
    
    def __init__(self, interest, clubid, communitygroupname, skipemail, dryrun=False):
        """initialize Rsu, Discourse, and base classes"""
        RsuUserCommunitySyncManager.__init__(self, interest, communitygroupname, skipemail, dryrun)
        RsuClubSyncManager.__init__(self, clubid)


class RsuClubNewMembersCommunitySyncManager(RsuClubCommunitySyncManager):
    """add members who joined a RunSignup club since the last run to a community group

    The incremental counterpart of RsuClubCommunitySyncManager (#739), meant to run
    every few minutes between full syncclub runs. It only adds: removals, invite
    renewals for existing members and drift correction stay with the full sync.

    A member is new if their membership_id is higher than the highest one stored in
    RsuClubSyncState by the last run. RunSignup assigns membership_id when the
    membership is created, in the same order as registration_date, and members of a
    family membership share one. Unlike registration_date, it has no same-second ties
    between memberships. Two cases are left to the full sync: someone added later to
    an existing family membership keeps its older membership_id, and a membership
    with a future start date. That one isn't returned until it starts, and by then
    a higher membership_id may have passed it, or the registered_after_timestamp
    filter may exclude it because it was registered more than a day earlier.

    Each run after the first asks RunSignup only for members registered since a day
    before the last run (see CLUB_MEMBERS_FILTER_MARGIN). The membership_id test still
    decides who is new, so the filter only makes the fetch smaller.

    A RunSignup failure on a routine run is logged at ERROR and the run returns
    with counts['failed'] set. Only once no run has succeeded for
    RSU_FAILURE_REPORT_AFTER does import_new() raise, so cron mails, and then only
    once until a run succeeds again (#757).

    A run with no new members makes one RunSignup call and no Discourse calls. When
    there are new members, it fetches only what those members need: the group id,
    the email lookup, each matched account's record (for its username and groups),
    and the pending invites if any member has no account.
    """

    def __init__(self, interest, clubid, communitygroupname, skipemail, dryrun=False):
        """initialize Rsu, Discourse, and base classes"""
        self.interest = interest
        RsuClubCommunitySyncManager.__init__(self, interest, clubid, communitygroupname, skipemail, dryrun)

    def get_all_members_from_service(self, registered_after=None):
        """get current club members, CLUB_MEMBERS_PER_PAGE per call

        :param registered_after: if given, a Unix timestamp sent as
            registered_after_timestamp, so only members registered after it are
            returned; if None, every current member is returned
        :rtype: list of club member records
        """
        page = 1
        members = []
        while True:
            # https://runsignup.com/API/club/:club_id/members/GET
            current_app.logger.debug(f'{self.get_all_members_from_service.__qualname__}(): retrieving club {self.clubid} '
                                     f'members page {page}, registered after {registered_after}')
            params = {
                'current_members_only': 'T',
                'results_per_page': CLUB_MEMBERS_PER_PAGE,
                'page': page,
            }
            if registered_after is not None:
                params['registered_after_timestamp'] = registered_after
            resp = rsu_get(self.rsu.club._(self.clubid).members.params(params),
                           f'club {self.clubid} members page {page}')
            pagemembers = resp.pop('club_members', [])
            members.extend(pagemembers)
            # a short page is the last one, so a normal run stops after one call
            if len(pagemembers) < CLUB_MEMBERS_PER_PAGE:
                break
            page += 1
        return members

    def import_new(self, after_membership_id=None, debug=False, debugrequests=False):
        """add club members whose membership_id is above the stored one to the community group

        The first run for a club and group has nothing stored. It records the current
        highest membership_id and adds nobody, since the full sync covers existing members.

        :param after_membership_id: use this instead of the stored membership_id, for
            testing with a dry run or to recover from a wrong stored value

        :rtype: dict with counts 'new' (members above the stored membership_id),
            'added' (accounts added to the group), 'invited' (invites created or given
            this group), 'unchanged' (already in the group or already invited to it),
            'excluded' (left out, not in a required group, #750), 'initialized' (the
            membership_id recorded by a first run, else None), and
            'failed' (True if RunSignup failed and the failure isn't being reported yet)
        :raises RsuResponseError: RunSignup failed on a first run, a dry run, an
            after_membership_id run, or when no run has succeeded for
            RSU_FAILURE_REPORT_AFTER and that hasn't been reported yet
        """
        self.set_logging(debug, debugrequests)
        counts = {'new': 0, 'added': 0, 'invited': 0, 'unchanged': 0, 'excluded': 0, 'initialized': None,
                  'failed': False}

        self.lock = InterProcessLock(COMMUNITY_LOCKFILE)
        self.lock.acquire()
        try:
            g.interest = self.interest
            localinterest = localinterest_query_params()['interest']
            state = RsuClubSyncState.query.filter_by(interest=localinterest, club_id=int(self.clubid),
                                                     groupname=self.communitygroupname).one_or_none()

            after = after_membership_id if after_membership_id is not None else (
                state.last_membership_id if state else None)

            # filter the fetch by the last check time, less a margin. Not on a first
            # run, which needs the highest membership_id of all current members, and
            # not with after_membership_id, which may reach back further than that
            registered_after = None
            if state and after_membership_id is None:
                lastchecked = state.last_checked_at.replace(tzinfo=timezone.utc)
                registered_after = int((lastchecked - CLUB_MEMBERS_FILTER_MARGIN).timestamp())

            try:
                allmembers = self.get_all_members_from_service(registered_after=registered_after)
            except RsuResponseError as e:
                # manual runs and first runs report every failure
                if self.dryrun or after_membership_id is not None or state is None:
                    raise
                def mark_reported(reported_at):
                    state.failure_reported_at = reported_at
                    db.session.commit()
                report_rsu_failure(e, state.last_checked_at, state.failure_reported_at,
                                   self.import_new.__qualname__, mark_reported)
                counts['failed'] = True
                return counts

            # kept at the baseline if the highest current membership has since ended
            highest = max([m['membership_id'] for m in allmembers]
                          + ([after] if after is not None else []), default=0)

            if after is None:
                counts['initialized'] = highest
            else:
                svcusers = {normalize_email(m['user']['email']): m for m in allmembers
                            if m['membership_id'] > after}
                counts['new'] = len(svcusers)

                if svcusers:
                    self._start_new_import(set(svcusers))
                    self._add_new_users(svcusers.values(), counts)

            # a dry run leaves the stored membership_id alone, so it can be repeated
            if not self.dryrun:
                now = datetime.now(timezone.utc).replace(tzinfo=None)
                if state:
                    state.last_membership_id = highest
                    state.last_checked_at = now
                    state.failure_reported_at = None
                else:
                    db.session.add(RsuClubSyncState(interest=localinterest, club_id=int(self.clubid),
                                                    groupname=self.communitygroupname,
                                                    last_membership_id=highest, last_checked_at=now))
                db.session.commit()
        finally:
            self.lock.release()

        return counts
