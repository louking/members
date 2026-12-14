===========================================
Coaching Admin Guide
===========================================

This guide is for the :term:`super admin` who sets up the :ref:`Participant Contacts view` for coaches.

.. _Coaching Setup:

Coaching Setup
=================

Give coaches access
-------------------
Only :term:`members <member>` who carry the ``participant contacts`` :term:`tag` can open the
:ref:`Participant Contacts view`. :term:`Super admins <super admin>` can always open it.

#. In the :ref:`Tags view`, create a :term:`tag` named exactly ``participant contacts``.
#. Add the :term:`tag` to the coaching :term:`positions <position>` in the :ref:`Positions view`. A :term:`member` gets
   access while they hold one of these :term:`positions <position>`, and loses it when the
   :term:`position` assignment ends.
#. To give access to a :term:`member` who doesn't hold a coaching :term:`position`, add the :term:`tag` to the
   :term:`member` directly in the :ref:`Tags view`.

Every coach with access sees every open training program.

Each coach also needs a **membertility** login. The tag decides what a coach can see, but a :term:`member` can only
log in if they have a :term:`security role` for **membertility**. Coaches should normally have the
*leadership-member* role, which they also need for their leadership :term:`tasks <task>`. Set **Role** in the
:ref:`Members view`. Coaches log in once on their phone. See the :ref:`Coaching Coach Guide`.

Add training programs
---------------------
Each training program is a season in a RunSignUp race. Add it in the :ref:`Training Programs view` with the
RunSignUp race ID, an **Open Date** and a **Close Date**. With **Open Behavior** set to *auto*, coaches see the
program from the open date through the close date.

The dates also choose the participants. A RunSignUp race keeps each season as a separate event, and the program uses the
race's events which start from the open date through the close date. Programs can share a race this way. For
example, Spring and Fall Half Marathon Training can be two programs with the same race ID, one dated January through
May and the other August through October.

When the race is renewed for the next year, change each program's dates to the new season. If no event starts
within a program's dates, coaches see a message saying so instead of a participant list.

**Open Behavior** *open* shows the program regardless of the dates, and *closed* hides it. Use *open* to try the
page before a program's open date, and *closed* to hide a program early. Set it back to *auto* afterward.
**Open Now** shows whether coaches see the program today.

.. _Coaching Community Group:

Give registrants FSRC Community access
--------------------------------------
Set **FSRC Community Group** on a program to add the registrants of its RunSignUp race to that FSRC Community
group. The group holds the registrants of the race's latest event, the one that starts last. A new registrant is
added within a few minutes while that event's registration is open. Every few hours a full sync also removes
anyone who is no longer registered, e.g., after a refund or transfer.

The group's name must start with ``train-``, e.g., ``train-halfmara``, and must not be a moderators group ending
with ``-mods``, e.g., ``train-halfmara-mods``. Since the sync removes everyone in the group who isn't a registrant,
this keeps a program from naming a club, committee, position or moderators group by mistake.

The group keeps its registrants after the event is over. When the race is renewed on RunSignUp for the next
season, the new event is the latest, so the full sync empties the group, and it fills again as people register
for the new season.

Set **FSRC Community Group** on a program for the first time after its race has been renewed for the new season,
and before registration opens. The first sync then only empties the group, and registrants are added as they
register. If the group is set before the renewal, the sync fills the group with the previous season's
registrants and emails an invite to each one who has no FSRC Community account. The first sync also removes
anyone already in the group who isn't a registrant, including coaches and moderators. Put them in the program's
moderators group instead, e.g., ``train-halfmara-mods``, which the sync doesn't change.

The program's **Open Date** and **Close Date** don't affect the sync. They only control what coaches see.

Several programs can name the same group, e.g., the spring and fall seasons of a program, which are events in one
race. Follow these rules, or the group gets the wrong registrants:

- All programs naming a group must have the same **RunSignUp Race ID**. A group whose programs have different
  races isn't synced, and the sync reports an error.
- Programs with the same race must all name the same group, or leave it blank. Every group on a race would get the
  same registrants, so if two programs with the same race name different groups, neither group is synced, and the
  sync reports an error.
- The race's events must not run at the same time. Only the latest event's registrants are synced, and if two
  events start at the same time, the group isn't synced and the sync reports an error.
- Don't add an event to the race that isn't a new season, e.g., a virtual option. If it starts last, the group is
  synced to its registrants instead.

A registrant who registered with an email that is on no FSRC Community account is matched to their club
membership, by their RunSignUp account or by name and birth date. If the membership's email is on an account, that
account is added. Otherwise the registration's email is invited. The membership list is updated every eight
hours, so someone who joins the club and registers within that time gets the invite, and the full sync moves them
to their account after the next membership update.

A registrant who was invited can instead add the email they registered with to their FSRC Community account. Once they
confirm it, the account is normally added to the group within about five minutes.

If the program's group is listed as a dependent group in the :ref:`Community Group Dependencies view`, e.g., under
``club-members``, only registrants who are in that group, or have a pending invite to it, are added. Anyone else
is left out, and is removed if they're already in the group. Someone who just registered is checked again every few
minutes for an hour, so a new club member can register right after joining. A registrant whose club membership lapses
is removed from the group at the next club members sync, even though they are still registered.

RunSignUp registration questions
--------------------------------
The phone number and emergency contacts come from the race's registration questions. **membertility** finds the
questions by their text, so the question wording matters when a new race is set up.

.. list-table::
    :header-rows: 1
    :stub-columns: 0
    :align: center

    *   - Shown as
        - Question text must contain
        - If the question is missing or unanswered
    *   - participant's phone
        - ``cell phone``
        - the phone number on the participant's RunSignUp account is used
    *   - emergency contact name
        - ``emergency contact name``
        - the contact is shown without a name
    *   - emergency contact phone
        - ``emergency contact phone``
        - the contact isn't shown

Upper and lower case don't matter. RunSignUp's suggested emergency contact questions already match.

A race can ask for more than one emergency contact. Each contact is shown in turn, the first one first. Start each
question with its contact's number, e.g., "1st Emergency Contact Name", "1st Emergency Contact Phone",
"2nd Emergency Contact Name" and "2nd Emergency Contact Phone". The name and phone with the same number are shown
together. Without the numbers, the first name question goes with the first phone question, and so on.

If no emergency contact has a phone, coaches see "Emergency: none given".
