-- Discourse Data Explorer queries used by the community module.
--
-- These run inside Discourse itself (Admin -> Plugins -> Data Explorer), not
-- in this app's own database -- Discourse has no API to create or update a
-- Data Explorer query, only to run one by numeric id, so there is nothing in
-- this repo that can push these definitions into Discourse for you. This file
-- exists only as a git-tracked record of what each configured query id is
-- supposed to contain, since the admin panel is otherwise the only place
-- that knowledge lives. If you edit a query in the admin panel, update the
-- matching section here in the same change -- nothing enforces the two
-- staying in sync.
--
-- Each query's id goes into the matching DISCOURSE_API_*_QUERY_<INTEREST>
-- config key (see CLAUDE.md "Discourse Config Keys").


-- =============================================================================
-- DISCOURSE_API_EVENT_LOCATIONS_QUERY_<INTEREST>
-- Used by: community_calendar.fetch_event_locations()
-- Purpose: bulk-resolve [event location="..."] for a set of post ids, in one
--   (paged) call instead of one /posts/{id}.json REST call per calendar event.
-- Params: int_list :post_ids -- post ids to fetch raw content for. MUST be
--   passed as a comma-separated string (e.g. "884,973"), not a JSON array --
--   an array's first element is silently dropped server-side. See CLAUDE.md's
--   Discourse API Quirks note on this for how it was diagnosed.
-- Returns: id, raw -- location is parsed out of raw by fetch_event_locations()
-- =============================================================================

-- [params]
-- int_list :post_ids = 0
-- int :page_size = 1000
-- int :page_num = 0

SELECT id, raw
FROM posts
WHERE id IN (:post_ids)
ORDER BY id
LIMIT :page_size
OFFSET (:page_num * :page_size)


-- =============================================================================
-- DISCOURSE_API_CATEGORY_GROUPS_QUERY_<INTEREST>
-- Used by: community_taxonomy.fetch_category_groups()
-- Purpose: category group permissions -- not exposed by any Discourse category
--   REST endpoint on this instance (neither /categories.json nor
--   /categories/{id}.json), even with an admin username.
-- Params: (none currently passed by fetch_category_groups())
-- Returns: category_id, group_name, permission_type
-- =============================================================================

SELECT
  cg.category_id,
  c.name AS category_name,
  g.name AS group_name,
  cg.permission_type
FROM category_groups cg
JOIN categories c ON c.id = cg.category_id
JOIN groups g ON g.id = cg.group_id
ORDER BY c.name, g.name


-- =============================================================================
-- DISCOURSE_API_INVITES_QUERY_FSRC
-- Used by: CommunitySyncManager.start_import() (community.py)
-- Purpose: pending Discourse invites, to reconcile against community group
--   membership for people who haven't signed up yet.
-- Params: :page_size / :page_num (paged via community.run_query_paged())
-- Returns: id, email, deleted_at, invalidated_at, redemption_count, expires_at
--   (only rows with email set, not deleted/invalidated, and
--   redemption_count == 0 are kept -- see start_import(). Expired invites
--   are kept so the sync can renew them via expires_at)
-- =============================================================================

-- [params]
-- int :page_num = 0
-- int :page_size = 1000

SELECT * from invites

ORDER BY id
LIMIT :page_size OFFSET (:page_num * :page_size)

-- =============================================================================
-- DISCOURSE_API_INVITE_GROUPS_QUERY_FSRC
-- Used by: CommunitySyncManager.start_import() (community.py)
-- Purpose: which groups each pending invite (see INVITES_QUERY above) is
--   targeted at.
-- Params: :page_size / :page_num (paged via community.run_query_paged())
-- Returns: invite_id, group_id
-- =============================================================================

-- [params]
-- int :page_num = 0
-- int :page_size = 1000

SELECT * from invited_groups

ORDER BY id
LIMIT :page_size OFFSET (:page_num * :page_size)

-- =============================================================================
-- DISCOURSE_API_USER_EMAIL_QUERY_FSRC
-- Used by: CommunitySyncManager (community.py)
-- Purpose: map email addresses to Discourse user ids, since Discourse's own
--   user-listing REST endpoints don't return email addresses. Only active
--   accounts are included, since an account which isn't active hasn't confirmed
--   its address. Discourse redeems the address's pending invite when it does.
-- Params: :page_size / :page_num (paged via community.run_query_paged())
-- Returns: the user_emails columns, of which email and user_id are used
-- =============================================================================

-- [params]
-- int :page_num = 0
-- int :page_size = 1000

SELECT ue.*
FROM user_emails ue
JOIN users u ON u.id = ue.user_id
WHERE u.active

ORDER BY ue.id
LIMIT :page_size OFFSET (:page_num * :page_size)

-- =============================================================================
-- DISCOURSE_API_GROUP_MEMBERS_QUERY_FSRC
-- Used by: CommunitySyncManager._fetch_group_member_ids() (community.py), for
--   community group dependencies (#750)
-- Purpose: the user ids in one group. The groups members REST endpoint returns
--   50 members per call, which would use too much of the 55/minute budget for
--   a group like club-members.
-- Params: int :group_id -- the group's id, sent as a string like the other
--   params; :page_size / :page_num (paged via community.run_query_paged())
-- Returns: user_id
-- =============================================================================

-- [params]
-- int :group_id = 0
-- int :page_num = 0
-- int :page_size = 1000

SELECT user_id FROM group_users
WHERE group_id = :group_id
ORDER BY user_id
LIMIT :page_size OFFSET (:page_num * :page_size)

-- =============================================================================
-- DISCOURSE_API_NEW_EMAILS_QUERY_<INTEREST>
-- Used by: community_emails.AlternateEmailCommunitySyncManager (syncemails, #742)
-- Purpose: accounts whose emails may qualify them for more groups, in one call:
--   those with a pending unexpired invite for one of their emails, and those with
--   an email added or changed in the last :hours hours. Discourse doesn't redeem
--   the invite when an address is added as an alternate email.
-- Params: int :hours -- not sent by syncemails, so the default applies. Must be
--   longer than the time between full syncs; :page_size / :page_num (paged via
--   community.run_query_paged())
-- Returns: user_id, username, email, account_groups, invite_id, invite_groups --
--   one row for each email of each account, and for each invite if an email has
--   more than one. The groups are comma separated names, null if none. Only active
--   accounts are returned.
-- =============================================================================

-- [params]
-- int :hours = 24
-- int :page_num = 0
-- int :page_size = 1000

WITH pending AS (
  SELECT ue.user_id, ue.email, i.id AS invite_id,
    string_agg(g.name, ',' ORDER BY g.name) AS invite_groups
  FROM invites i
  JOIN user_emails ue ON lower(ue.email) = lower(i.email)
  JOIN invited_groups ig ON ig.invite_id = i.id
  JOIN groups g ON g.id = ig.group_id
  WHERE i.deleted_at IS NULL AND i.invalidated_at IS NULL
    AND i.redemption_count = 0 AND i.expires_at > now()
  GROUP BY ue.user_id, ue.email, i.id
)
SELECT u.id AS user_id, u.username, ue.email,
  (SELECT string_agg(g.name, ',' ORDER BY g.name)
   FROM group_users gu JOIN groups g ON g.id = gu.group_id
   WHERE gu.user_id = u.id AND NOT g.automatic) AS account_groups,
  p.invite_id, p.invite_groups
FROM users u
JOIN user_emails ue ON ue.user_id = u.id
LEFT JOIN pending p ON p.user_id = u.id AND p.email = ue.email
WHERE u.id > 0 AND u.active AND NOT u.staged
  AND (u.id IN (SELECT user_id FROM pending)
       OR u.id IN (SELECT user_id FROM user_emails
                   WHERE updated_at > now() - :hours * interval '1 hour'))
ORDER BY u.id, ue.email, p.invite_id
LIMIT :page_size OFFSET (:page_num * :page_size)
