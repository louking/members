===========================================
Super Admin Reference
===========================================

.. _Applications view:

Applications view
====================
**Navigation:** Super > Applications

The Applications view has one entry per **loutilities** application. This should only be changed by the software development team.

.. note::
    This data is in the common database. See :ref:`Single Sign-On` for details about how the common database is used.

.. image:: images/applications-view.*
    :align: center


.. _Community Group Dependencies view:

Community Group Dependencies view
=================================
**Navigation:** Super > Community Group Dependencies

Lists FSRC Community groups whose members must also be in another group, e.g., training program groups which are
only for club members. Each entry names a required group and the groups which depend on it.

A member of a dependent group must be a member of the required group, or have a pending invite to it. Anyone else
is removed:

- The required group's full sync, e.g., the club members sync, removes from each dependent group everyone who
  isn't in the required group after the sync. It checks every member of the dependent group, so it also removes
  people added by hand, and works for dependent groups which have no sync of their own. A pending invite which
  includes a dependent group but not the required group has the dependent group taken off.
- Each dependent group's own sync, from a position tag or a training program, doesn't add anyone who isn't in the
  required group, and removes them if they are already in the dependent group.

Membership is checked by FSRC Community account, so a member whose tag or registration email differs from their
club membership email still counts, as long as both emails are on the same account. A new club member who hasn't
signed up yet counts once they are invited to the required group. Their invite then gets the dependent group too.

Someone who joins the club and registers for a training program right away is normally in the program's group within
about seven minutes. If the registration is checked before they are in the required group, or invited to it, it's
checked again every few minutes for an hour after they registered. If they qualify later than that, the next full
sync, within a few hours, adds them.

Someone who adds another email to their FSRC Community account, and confirms it, is normally added within about five
minutes to the groups that email qualifies them for. For example, a leader who signed up with their membership email
adds the address their position uses. The rule above still applies, so they must also be in the required group.

There are no exceptions. Don't list a group which needs members who aren't in the required group, e.g., coaches
who aren't club members. Put them in a group which isn't listed, such as the program's moderators group.

The list starts empty, so the syncs don't change until an entry is added. Before adding an entry, ask the software
development team to run the affected syncs as a dry run, to see who would be removed.

    :Required Group:
        the FSRC Community group, e.g., ``club-members``, whose members alone may be in the dependent groups. A
        group can be the required group of only one entry. It can't be changed once the entry is saved, since the
        dependent groups' syncs would then remove everyone who isn't in the new group. For a different required
        group, create a new entry

    :Dependent Groups:
        the FSRC Community groups whose members must also be in the required group. Must not include the required
        group. A group listed under two entries must be in both required groups

The choices for both fields come from the FSRC Community's groups, leaving out automatic groups such as trust
levels.

Someone the required group's sync removes from a dependent group is added back after they qualify again. See
:ref:`Community Group Removals view`.

.. image:: images/community-group-dependencies-view.*
    :align: center

.. image:: images/community-group-dependencies-edit.*
    :align: center

.. _Community Group Removals view:

Community Group Removals view
=============================
**Navigation:** Super > Community Group Removals

Lists the people a required group's full sync has removed from a dependent group (see
:ref:`Community Group Dependencies view`), e.g., because their club membership lapsed. When someone is back in every
group the dependent group requires, the required group's next full sync adds them back to the dependent group and
deletes the entry. This happens within a few minutes if they got back into the required group by adding their
membership email to their FSRC Community account. This is for groups managed by hand. A group with its own sync, from
a position tag or a training program, gets its members back from that sync, which deletes the group's entries.

Delete an entry to keep someone from being added back, e.g., if they gave up a role while their membership was lapsed.
Entries can't be added or changed.

An entry is also deleted after a year, or if its group is no longer a dependent group. Pending invites which had a
dependent group taken off aren't listed, and aren't restored.

When a group managed by hand is first made a dependent group, everyone in it who isn't in the required group is
removed and listed here. Any of them who joins the required group within a year is added back, unless their entry is
deleted.

    :Username:
        the person's FSRC Community username when they were removed

    :Removed From:
        the dependent group

    :Not In:
        the required group they weren't in

    :Date:
        when they were removed

.. image:: images/community-group-removals-view.*
    :align: center

.. _Email Templates view:

Email Templates view
======================
**Navigation:** Super > Email Templates

The Email Templates view has one entry per system email type. For details of the substitution variable
usage, see the indicated software module(s).

.. list-table:: email types and substitution variables
    :widths: 15 15 40 30
    :header-rows: 0
    :stub-columns: 0
    :align: center

    *   - **module**
        - **email type**
        - **substitution variables**
        - **software module(s)**
    *   - leadership task
        - leader-email
        - members, member.tasks, task.task, task.expires
        - `leadership_emails.py <https://github.com/louking/members/blob/master/members/scripts/leadership_emails.py>`__
    *   - leadership task
        - member-email
        - tasks, task.task, task.status, task.expires
        - `leadership_emails.py <https://github.com/louking/members/blob/master/members/scripts/leadership_emails.py>`__

.. image:: images/email-templates-view.*
    :align: center


.. _Files view:

Files view
=================
**Navigation:** Super Files

The Files view gives the superadmin visibility into the files which were uploaded into the system.

.. image:: images/files-view.*
    :align: center


.. _Interests view:

Interests view
===============
**Navigation:** Super > Interests

The Interests view gives the superadmin control over what :term:`interests <interest>` are available to what
applications, and to control what users/:term:`members <member>` are able to access what :term:`interests <interest>`
(the latter is also available via the :ref:`Members view`).

.. note::
    This data is in the common database. See :ref:`Single Sign-On` for details about how the common database is used.
..

    :Description:
        name of interest, used for the select in the banner in all the views

    :Slug:
        used to identify the :term:`interest` in URLs

    :Public:
        *yes* or *no* for whether this :term:`interest` is visible via the public interface

    :Applications:
        applications within which this :term:`interest` is shown

    :Users:
        users/:term:`members <member>` who are able to use this :term:`interest`

.. image:: images/interests-view.*
    :align: center


.. _Interest Attributes view:

Interest Attributes view
===========================
**Navigation:** Super > Interest Attributes

The Interest Attributes view allows the superadmin to control certain attributes which may be specified by
:term:`interest`.

.. note::
    This data is in the local application database.
..

    :Interest:
        this view is pre-populated with :term:`interests <interest>` which are defined in the :ref:`Interests view`

    :Initial Expiration:
        Expiration Date to be used for :term:`tasks <task>` which have **Period** defined and have not ever been marked
        complete

    :From Email:
        email address to be used as the from address for emails sent by the system

.. image:: images/interest-attributes-view.*
    :align: center


.. _Roles view:

Roles view
=============
**Navigation:** Super > Roles

The Roles view is used to define :term:`security roles <security role>` and assign them to specific applications.
This must be coordinated with the software developement and is therefore best left to the software development
team to configure.

    :Name:
        name of the :term:`security role`, as used by the application internally

    :Description:
        description of the :term:`security role`, i.e., what it means to the user/:term:`member` system capabilities

    :Applications:
        applications which use this :term:`security role`

.. note::
    This data is in the common database. See :ref:`Single Sign-On` for details about how the common database is used.
..

.. image:: images/roles-view.*
    :align: center


.. _Training Programs view:

Training Programs view
======================
**Navigation:** Super > Training Programs

Lists the training programs whose participants the coaching module's :ref:`Participant Contacts view` can show.

    :Name:
        the name on the program's button in the :ref:`Participant Contacts view`

    :RSU Race ID:
        the RunSignUp race ID, shown as ``raceId=`` in the address of the race's RunSignUp admin pages,
        e.g., 53524.
        **membertility** checks with RunSignUp that the race exists when the entry is saved. Programs can share a
        race. See :ref:`Coaching Setup`.

    :Open Behavior:
        one of *auto*, *open*, or *closed*. Normally *auto*, which shows the program to coaches from **Open Date**
        through **Close Date**. *open* shows the program regardless of the dates, e.g., for testing. *closed* hides
        it.

    :Open Date:
        first day coaches see the program, when **Open Behavior** is *auto*. The program's participants come from
        the race's events which start from **Open Date** through **Close Date**

    :Close Date:
        last day coaches see the program, when **Open Behavior** is *auto*. Must be on or after **Open Date**

    :Open Now:
        whether coaches see the program today. Display only

    :FSRC Community Group:
        the FSRC Community group to sync the registrants of the race's latest event to. The name must start with
        ``train-`` and must not end with ``-mods``. Leave blank to not sync.
        Programs naming the same group, e.g., each season of a program, must have the same race. See
        :ref:`Coaching Community Group`

.. image:: images/training-programs-view.*
    :align: center

.. image:: images/training-programs-edit.*
    :align: center
