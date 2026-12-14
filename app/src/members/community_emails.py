'''
community_emails - add accounts to FSRC Community groups when they add an email (#742)
======================================================================================

The syncs put a club member, training program registrant or tagged leader in a group by
their email. If it's on no FSRC Community account, they invite it. When the person later
adds that address to an account they already have, Discourse doesn't redeem the invite,
so without this they'd wait for the next full sync.

flask community syncemails runs every few minutes. It makes one Data Explorer query, for
accounts which have a pending invite for one of their emails, or an email added or
changed in the last day. See AlternateEmailCommunitySyncManager for how it finds the
groups each one belongs in. It only adds. Removals stay with the full syncs.
'''

# standard
from datetime import date, datetime, timedelta, timezone

# pypi
from flask import current_app, g
from fasteners import InterProcessLock
from fluent_discourse import DiscourseError
from requests.exceptions import RequestException

# homegrown
from .community import CommunitySyncManager, COMMUNITY_LOCKFILE, GROUP_REMOVAL_KEEP
from .model import db, CommunityGroupLeftOut, localinterest_query_params

# a CommunityGroupLeftOut entry older than this is ignored. Each full sync of the group
# refreshes its entries, so an older one is for a group which is no longer synced
LEFT_OUT_KEEP = timedelta(days=1)


def _names(value):
    '''
    :param value: comma separated group names from the query, or None
    :return: list of group names
    '''
    return value.split(',') if value else []


class AlternateEmailCommunitySyncManager(CommunitySyncManager):
    '''
    add accounts to the community groups they qualify for through an added email

    The groups an account is added to come from

    * its pending invites. A sync invites an address which is on no account, to the
      groups the address belongs in
    * CommunityGroupLeftOut. An address which didn't meet its group's dependencies
      (#750) was left out, and not invited
    * CommunityGroupRemoval. The account was removed from a dependent group managed by
      hand, when it was no longer in the required group

    An account is only added to a group if it's in every group that one requires, either
    already or added by this run.

    Unlike the other managers, this isn't for a single group.

    :param interest: interest short name
    :param dryrun: if True, print each Discourse write instead of making it, and leave
        the stored entries alone
    '''

    def __init__(self, interest, dryrun=False):
        super().__init__(interest, None, skipemail=True, dryrun=dryrun)

    def import_new(self, debug=False, debugrequests=False):
        '''
        add accounts to the groups they now qualify for

        If the query fails, e.g., because the FSRC Community is being rebuilt, that's
        logged at ERROR but isn't raised, so cron doesn't mail every few minutes. The
        next run finds the same accounts, and the full syncs still fail.

        :return: {username: [group name, ...], ...} for the accounts added to groups, or
            in a dry run those which would be, or None if the query failed
        :raises ValueError: the query isn't configured
        :raises DiscourseError: the query failed in a dry run
        '''
        self.set_logging(debug, debugrequests)
        key = f'DISCOURSE_API_NEW_EMAILS_QUERY_{self.interest.upper()}'
        query_id = current_app.config.get(key)
        if query_id is None:
            raise ValueError(f'{key} must be configured')

        results = {}
        with InterProcessLock(COMMUNITY_LOCKFILE):
            try:
                accounts = self._fetch_accounts(query_id)
            except (DiscourseError, RequestException) as e:
                if self.dryrun:
                    raise
                current_app.logger.error(f'{self.import_new.__qualname__}(): new emails query {query_id} failed: {e}')
                return None
            if not accounts:
                return results

            self._load_dependencies()
            leftouts = self._left_outs()
            oldest = date.today() - GROUP_REMOVAL_KEEP
            removals = [removal for removal in self._removals()
                        if removal.groupname in self.requirements and removal.removed_on >= oldest]
            for userid, account in accounts.items():
                added = self._sync_account(
                    userid, account,
                    [leftout for leftout in leftouts if leftout.email in account['emails']],
                    [removal for removal in removals if removal.community_user_id == userid])
                if added:
                    results[account['username']] = added
        return results

    def _fetch_accounts(self, query_id):
        '''
        get the accounts to check

        :param query_id: Data Explorer query id, see discourse_data_explorer_queries.sql
        :return: {user id: {'username', 'emails': set of emails, 'groups': set of group
            names, 'invites': {invite id: {'id', 'email', 'groups': list of group
            names}}}, ...}
        '''
        columns, rows = self._run_query_paged(query_id)
        accounts = {}
        for row in (dict(zip(columns, values)) for values in rows):
            account = accounts.setdefault(row['user_id'], {
                'username': row['username'], 'emails': set(), 'groups': set(_names(row['account_groups'])),
                'invites': {},
            })
            # Discourse stores emails in lower case, like normalize_email()
            account['emails'].add(row['email'])
            if row['invite_id']:
                account['invites'][row['invite_id']] = {
                    'id': row['invite_id'], 'email': row['email'], 'groups': _names(row['invite_groups'])}
        # _apply_changes() gets usernames from here
        self.id2users = {userid: {'username': account['username']} for userid, account in accounts.items()}
        return accounts

    def _left_outs(self):
        '''
        :return: list of this interest's current CommunityGroupLeftOut entries
        '''
        g.interest = self.interest
        localinterest = localinterest_query_params()['interest']
        oldest = datetime.now(timezone.utc).replace(tzinfo=None) - LEFT_OUT_KEEP
        return CommunityGroupLeftOut.query.filter_by(interest=localinterest).filter(
            CommunityGroupLeftOut.updated_at >= oldest).all()

    def _sync_account(self, userid, account, leftouts, removals):
        '''
        add an account to the groups it qualifies for, and clear what they came from

        An invite, left out entry or removal is cleared once the account is in its
        group. Otherwise someone removed from the group by hand would be added back by
        the next run.

        :param userid: FSRC Community user id
        :param account: account from _fetch_accounts()
        :param leftouts: CommunityGroupLeftOut entries for the account's emails
        :param removals: CommunityGroupRemoval entries for the account
        :return: list of names of the groups it was added to, or would be in a dry run
        '''
        groups = set(account['groups'])
        wanted = {entry.groupname for entry in leftouts + removals}
        for invite in account['invites'].values():
            wanted |= set(invite['groups'])
        wanted -= groups

        # a group may require another one added here, so repeat until none qualify
        added = []
        while ready := sorted(name for name in wanted if self.requirements.get(name, set()) <= groups):
            for groupname in ready:
                wanted.remove(groupname)
                if self._add_to_group(userid, groupname):
                    groups.add(groupname)
                    added.append(groupname)
        for groupname in sorted(wanted):
            current_app.logger.info(f'{self._sync_account.__qualname__}(): {groupname}: {account["username"]} left out, '
                                    f'not in {", ".join(sorted(self.requirements[groupname] - groups))}')

        for invite in account['invites'].values():
            self._clear_invite(invite, groups, account['username'])
        if not self.dryrun:
            for entry in leftouts + removals:
                if entry.groupname in groups:
                    db.session.delete(entry)
            db.session.commit()
        return added

    def _add_to_group(self, userid, groupname):
        '''
        :param userid: FSRC Community user id
        :param groupname: community group name
        :return: True if the account was added, or would be in a dry run. A failure is
            logged at ERROR
        '''
        try:
            groupid = self._group_id(groupname)
        except (DiscourseError, RequestException, ValueError) as e:
            current_app.logger.error(f'{self._add_to_group.__qualname__}(): user id {userid} not added to '
                                     f'{groupname}: {e}')
            return False
        added, _ = self._apply_changes(groupname=groupname, groupid=groupid, add_userids={userid},
                                       remove_userids=set(), remove_group_invites=set())
        return self.dryrun or userid in added

    def _clear_invite(self, invite, groups, username):
        '''
        take the groups an account is in off its invite, or delete the invite if that's
        all of them

        :param invite: invite from _fetch_accounts()
        :param groups: names of the groups the account is in
        :param username: account's username, for a dry run's output
        '''
        remaining = [name for name in invite['groups'] if name not in groups]
        if len(remaining) == len(invite['groups']):
            return
        try:
            if remaining:
                self._update_invite(invite, [self._group_id(name) for name in remaining], renew=False,
                                    caller=self._clear_invite.__qualname__, groupname=username)
            elif not self._skip_for_dryrun(f'delete invite {invite["id"]} for {invite["email"]}', username):
                self.discourse.invites.json.delete({'id': invite['id']})
        except (DiscourseError, RequestException, ValueError) as e:
            current_app.logger.error(f'{self._clear_invite.__qualname__}(): error clearing Discourse invite for email '
                                     f'{invite["email"]}: {e}')
