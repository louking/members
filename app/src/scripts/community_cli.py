"""
community_cli - cli tasks needed for community management (discourse integration)
"""

# standard

# pypi
from flask import g, current_app
from flask.cli import with_appcontext
from click import argument, group, option

# homegrown
from scripts import catch_errors, ParameterError
from members.community import RsuClubCommunitySyncManager, RsuClubNewMembersCommunitySyncManager, \
    DbTagCommunitySyncManager, make_discourse_client
from members.community_emails import AlternateEmailCommunitySyncManager
from members.community_races import sync_programs, sync_new_registrants
from members.community_taxonomy import fetch_all, build_docx
from members.community_events import import_events as _import_events
from members.community_review import check_pending_reviews

# needs to be before any commands
@group()
def community():
    """Perform community module tasks"""
    pass

@community.command()
@argument('interest')
@option('--group', 'groupname', default=None, help='only sync this FSRC Community group')
@option('--skipemail', is_flag=True, help='if set, skip sending email to new community user')
@option('--dry-run', is_flag=True, help='Print the Discourse changes that would be made without making them')
@option('--debug', is_flag=True, help='enable debug logging')
@option('--debugrequests', is_flag=True, help='enable requests debug logging')
@with_appcontext
@catch_errors
def syncraces(interest, groupname, skipemail, dry_run, debug, debugrequests):
    """
    Sync each community group named by a training program from RunSignup
    registrants within interest [interest]. Training programs and their groups are
    set in Super > Training Programs; a program without a group isn't synced. The
    programs naming a group must have the same race; the group gets the registrants
    of the race's latest event, and is emptied if that event has none. Adds and
    removes.
    """
    results = sync_programs(interest, skipemail=skipemail, dryrun=dry_run, groupname=groupname,
                            debug=debug, debugrequests=debugrequests)
    if groupname is not None and not results:
        raise ParameterError(f'no training program has FSRC Community group {groupname}')
    if debug:
        for group, result in results.items():
            print(f"{group}: synced {result['registrants']} registrants of event {result['event_id']}")


@community.command('syncraces-new')
@argument('interest')
@option('--group', 'groupname', default=None, help='only sync this FSRC Community group')
@option('--skipemail', is_flag=True, help='if set, skip sending email to new community user')
@option('--dry-run', is_flag=True, help='Print the Discourse changes that would be made without making them, '
                                         'and leave the stored registration id alone')
@option('--after-registration-id', type=int, default=None,
        help='with --group, treat registrations above this id as new, instead of the stored value, '
             'and poll even if registration is closed')
@option('--debug', is_flag=True, help='enable debug logging, and print a summary even when nothing was added')
@option('--debugrequests', is_flag=True, help='enable requests debug logging')
@with_appcontext
@catch_errors
def syncraces_new(interest, groupname, skipemail, dry_run, after_registration_id, debug, debugrequests):
    """
    Add training program registrants who registered since the last run to each
    community group named by a training program within interest [interest]. Only
    the latest event of the programs' race is polled, and only while its
    registration is open. New registrants are those whose registration id is above
    the highest one stored by the last run; the first run for a group only records
    it. A registrant left out because they aren't in a group this one requires is
    checked again by each run for an hour after they registered. Never removes anyone; the full syncraces handles removals. Intended to run
    every few minutes via cron; prints nothing unless someone was added or invited,
    or on a first run (or with --debug), so routine runs don't generate cron mail.
    """
    if after_registration_id is not None and groupname is None:
        raise ParameterError('--after-registration-id needs --group')
    results = sync_new_registrants(interest, skipemail=skipemail, dryrun=dry_run, groupname=groupname,
                                   after_registration_id=after_registration_id,
                                   debug=debug, debugrequests=debugrequests)
    if groupname is not None and not results:
        raise ParameterError(f'no training program has FSRC Community group {groupname}')

    for name, counts in results.items():
        # RunSignup failed; already logged at ERROR, and import_new() raises once the
        # failure has gone on long enough to report
        if counts['failed']:
            if debug:
                print(f"{name}: RunSignup request failed, see log")
        elif counts['closed']:
            if debug:
                print(f"{name}: registration closed, not polled")
        elif counts['initialized'] is not None:
            print(f"{name}: first run, " + ('would record' if dry_run else 'recorded')
                  + f" highest registration id {counts['initialized']}, no registrants added")
        # someone the next run checks again isn't reported until it gives up on them
        elif debug or counts['added'] or counts['invited'] or counts['excluded'] > counts['retry']:
            print(f"{name}: new={counts['new']} added={counts['added']} "
                  f"invited={counts['invited']} unchanged={counts['unchanged']} excluded={counts['excluded']} "
                  f"retry={counts['retry']}")


@community.command()
@argument('interest')
@argument('clubid')
@argument('communitygroupname')
@option('--skipemail', is_flag=True, help='if set, skip sending email to new community user')
@option('--dry-run', is_flag=True, help='Print the Discourse changes that would be made without making them')
@option('--debug', is_flag=True, help='enable debug logging')
@option('--debugrequests', is_flag=True, help='enable requests debug logging')
@with_appcontext
@catch_errors
def syncclub(interest, clubid, communitygroupname, skipemail, dry_run, debug, debugrequests):
    """
    Sync community group [communitygroupname] membership from RunSignup
    membership organization [clubid] members within interest [interest]
    """
    grpmgr = RsuClubCommunitySyncManager(interest, clubid, communitygroupname, skipemail, dryrun=dry_run)
    grpmgr.import_group(debug=debug, debugrequests=debugrequests)


@community.command('syncclub-new')
@argument('interest')
@argument('clubid')
@argument('communitygroupname')
@option('--skipemail', is_flag=True, help='if set, skip sending email to new community user')
@option('--dry-run', is_flag=True, help='Print the Discourse changes that would be made without making them, '
                                         'and leave the stored membership_id alone')
@option('--after-membership-id', type=int, default=None,
        help='treat members above this membership_id as new, instead of the stored value')
@option('--debug', is_flag=True, help='enable debug logging, and print a summary even when nothing was added')
@option('--debugrequests', is_flag=True, help='enable requests debug logging')
@with_appcontext
@catch_errors
def syncclub_new(interest, clubid, communitygroupname, skipemail, dry_run, after_membership_id, debug, debugrequests):
    """
    Add RunSignup membership organization [clubid] members who joined since the
    last run to community group [communitygroupname] within interest [interest].
    New members are those whose membership_id is above the highest one stored by
    the last run; the first run only records it. Never removes anyone; the full
    syncclub handles removals. Intended to run every few minutes via cron; prints
    nothing unless someone was added or invited, or on the first run (or with
    --debug), so routine runs don't generate cron mail.
    """
    grpmgr = RsuClubNewMembersCommunitySyncManager(interest, clubid, communitygroupname, skipemail, dryrun=dry_run)
    counts = grpmgr.import_new(after_membership_id=after_membership_id, debug=debug, debugrequests=debugrequests)

    # RunSignup failed; already logged at ERROR, and import_new() raises once the
    # failure has gone on long enough to report
    if counts['failed']:
        if debug:
            print(f"{communitygroupname}: RunSignup request failed, see log")
    elif counts['initialized'] is not None:
        print(f"{communitygroupname}: first run, " + ('would record' if dry_run else 'recorded')
              + f" highest membership_id {counts['initialized']}, no members added")
    elif debug or counts['added'] or counts['invited'] or counts['excluded']:
        print(f"{communitygroupname}: new={counts['new']} added={counts['added']} "
              f"invited={counts['invited']} unchanged={counts['unchanged']} excluded={counts['excluded']}")


@community.command()
@argument('interest')
@argument('tagname')
@argument('communitygroupname')
@option('--skipemail', is_flag=True, help='if set, skip sending email to new community user')
@option('--dry-run', is_flag=True, help='Print the Discourse changes that would be made without making them')
@option('--debug', is_flag=True, help='enable debug logging')
@option('--debugrequests', is_flag=True, help='enable requests debug logging')
@with_appcontext
@catch_errors
def synctag(interest, tagname, communitygroupname, skipemail, dry_run, debug, debugrequests):
    """
    Sync community group [communitygroupname]  within interest [interest] with users tagged with position
    tag [tagname]
    """
    grpmgr = DbTagCommunitySyncManager(interest, tagname, communitygroupname, skipemail, dryrun=dry_run)
    grpmgr.import_group(debug=debug, debugrequests=debugrequests)


@community.command()
@argument('interest')
@option('--dry-run', is_flag=True, help='Print the Discourse changes that would be made without making them')
@option('--debug', is_flag=True, help='enable debug logging, and print a summary even when nothing was added')
@option('--debugrequests', is_flag=True, help='enable requests debug logging')
@with_appcontext
@catch_errors
def syncemails(interest, dry_run, debug, debugrequests):
    """
    Add accounts to the community groups they qualify for through an email they
    added to their account, within interest [interest]. The groups come from the
    pending invite for the address, and from what the other syncs left out because
    of a community group dependency. Never removes anyone; the full syncs handle
    removals. Intended to run every few minutes via cron; prints nothing unless
    someone was added (or with --debug), so routine runs don't generate cron mail.
    """
    added = AlternateEmailCommunitySyncManager(interest, dryrun=dry_run).import_new(debug=debug,
                                                                                    debugrequests=debugrequests)
    # the query failed; already logged at ERROR
    if added is None:
        if debug:
            print('FSRC Community query failed, see log')
        return
    for username, groupnames in added.items():
        print(f"{username}: {'would add' if dry_run else 'added'} to {', '.join(groupnames)}")
    if debug and not added:
        print('no accounts to add')


@community.command('export-taxonomy')
@argument('interest')
@option('--output', default='discourse-taxonomy.docx', show_default=True,
        help='Output .docx filename')
@option('--json', 'save_json', is_flag=True, help='Also save a raw JSON snapshot alongside the docx')
@with_appcontext
@catch_errors
def export_taxonomy(interest, output, save_json):
    """
    Export Discourse forum taxonomy and configuration for interest [interest] to a .docx file.
    """
    import json as _json

    uinterest = interest.upper()
    base_url = current_app.config[f'DISCOURSE_API_URL_{uinterest}']
    api_key = current_app.config[f'DISCOURSE_API_KEY_{uinterest}']
    api_username = current_app.config[f'DISCOURSE_API_INVITE_USERNAME_{uinterest}']
    category_groups_query_id = current_app.config.get(f'DISCOURSE_API_CATEGORY_GROUPS_QUERY_{uinterest}')

    data = fetch_all(base_url, api_key, api_username,
                     category_groups_query_id=category_groups_query_id)

    if save_json:
        json_path = output.replace('.docx', '.json')
        with open(json_path, 'w') as f:
            _json.dump(data, f, indent=2, default=str)
        print(f'  JSON snapshot saved: {json_path}')

    print('  Building document...', end=' ', flush=True)
    doc = build_docx(data, base_url)
    doc.save(output)
    print('OK')
    print(f'\nSaved: {output}')


@community.command('import-events')
@argument('interest')
@option('--csv-file', default='fsrc_events_2026.csv', show_default=True,
        help='CSV from export_fsrc_events.py')
@option('--category-id', required=True, type=int,
        help='Discourse category ID to post events into')
@option('--state-file', default='fsrc_import_state.json', show_default=True,
        help='JSON file tracking imported event IDs for idempotency')
@option('--post-as', default=None,
        help='Discourse username to author topics as (overrides DISCOURSE_API_EVENT_USERNAME, '
             'which falls back to DISCOURSE_API_INVITE_USERNAME if unset)')
@option('--dry-run', is_flag=True, help='Print what would be posted without posting')
@option('--debug', is_flag=True, help='Enable debug logging')
@with_appcontext
@catch_errors
def import_events(interest, csv_file, category_id, state_file, post_as, dry_run, debug):
    """
    Create Discourse topics for events in CSV_FILE within interest [interest].
    Idempotent: skips events already recorded in STATE_FILE. Re-run safely after
    fixing tags or editing the CSV.
    """
    if debug:
        import logging
        logging.getLogger().setLevel(logging.DEBUG)

    uinterest = interest.upper()
    base_url = current_app.config[f'DISCOURSE_API_URL_{uinterest}']
    username = post_as or current_app.config.get(f'DISCOURSE_API_EVENT_USERNAME_{uinterest}')
    discourse = make_discourse_client(interest, username=username)

    _import_events(
        interest=interest,
        csv_file=csv_file,
        category_id=category_id,
        state_file=state_file,
        discourse=discourse,
        base_url=base_url,
        dry_run=dry_run,
        log=current_app.logger,
    )


@community.command('notify-pending-reviews')
@argument('interest')
@option('--category-slug', 'category_slugs', required=True, multiple=True,
        help='Discourse category slug to poll for pending review items (repeatable)')
@option('--pending-hours', default=2.0, show_default=True, type=float,
        help='minimum age (hours) of a pending item before the first notice is sent')
@option('--escalation-hours', default=24.0, show_default=True, type=float,
        help='hours after the last notice to re-notify if still pending')
@option('--post-as', default=None,
        help='Discourse username to send the PM as (overrides DISCOURSE_API_REVIEW_USERNAME, '
             'which falls back to DISCOURSE_API_INVITE_USERNAME if unset)')
@option('--dry-run', is_flag=True, help='Report what would be sent without sending or recording state')
@option('--debug', is_flag=True, help='Print a summary even when there is nothing to report')
@with_appcontext
@catch_errors
def notify_pending_reviews(interest, category_slugs, pending_hours, escalation_hours, post_as, dry_run, debug):
    """
    Notify each category's moderator group(s) about pending Discourse review-queue
    items within interest [interest]. Intended to run frequently via cron; prints
    nothing unless something was notified, escalated, resolved, or errored (or
    --debug is set), so routine runs don't generate cron mail.
    """
    uinterest = interest.upper()
    base_url = current_app.config[f'DISCOURSE_API_URL_{uinterest}']
    username = post_as or current_app.config.get(f'DISCOURSE_API_REVIEW_USERNAME_{uinterest}')
    discourse = make_discourse_client(interest, username=username)

    counts = check_pending_reviews(
        interest=interest,
        discourse=discourse,
        category_slugs=list(category_slugs),
        base_url=base_url,
        pending_hours=pending_hours,
        escalation_hours=escalation_hours,
        dry_run=dry_run,
        log=current_app.logger,
    )

    if debug or any(counts[k] for k in ('notified', 'escalated', 'resolved', 'errors')):
        print(f"checked={counts['checked']} notified={counts['notified']} "
              f"escalated={counts['escalated']} resolved={counts['resolved']} errors={counts['errors']}")

