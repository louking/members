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
