# n8n Admissions Automation (rebuilt)

Nine n8n workflows: the automation layer I built for the admissions operation
of a multi-region data education provider, from the first enquiry to the
handover to Student Services. The business account, with the outcomes, is on
my portfolio:
[Automating admissions from first enquiry to student handover](https://bart.fridai.dev/briefs/iod-automation/).

Rebuilt in 2026 on current n8n from the documented design of a system I built
and ran from late 2024. The original workflows belong to the employer and
contain customer data. Everything here runs on synthetic data.

You can import the files and press Execute with no credentials. Every node
that calls a service or a model carries pinned synthetic output, and every
rule runs for real.

Three ways to read this, from least to most effort:

- **Browse.** Each workflow has a screenshot of its canvas after a run, under [The workflows](#the-workflows).
- **Open one in n8n.** Import a single file from the editor's menu and press Execute. See [Run it](#run-it).
- **Check all nine.** One command runs every workflow and compares each rule's output with the expected file.

![Canvas of workflow 08, the enrolment handover, after a run](img/08-enrolment-handover.png)

## How the pieces fit

```mermaid
flowchart LR
  E1["Email arrives in the shared inbox or an adviser's inbox"] --> W02["02 Enquiry draft"]
  E2["A missed first call is logged in HubSpot"] --> W03["03 Missed first call"]
  E3["The morning after a webinar"] --> W04["04 Webinar follow-up"]
  E4["Dialpad has a call transcript ready"] --> W05["05 Call notes and coaching"]
  E5["Adviser records a consultation outcome"] --> W06["06 Consultation outcome and alternative entry"]
  E6["Manager switches scheduling mode on, then each working morning"] --> W07["07 Scheduling mode"]
  E7["Adviser confirms an enrolment in HubSpot"] --> W08["08 Enrolment handover"]
  W02 & W03 & W04 & W05 & W06 & W08 -->|call| W01["01 Contact and course context"]
  E8["Any workflow fails"] --> W09["09 Error handler"]
```

| Workflow | Where a person decides | Model calls |
|---|---|---|
| 01 Contact and course context | Nowhere; it only reads | None |
| 02 Enquiry draft | The adviser edits and sends the draft. The workflow has no send step | One, to write the draft |
| 03 Missed first call | Nowhere; the sequence is the team's own template | None |
| 04 Webinar follow-up | Nowhere; the sequences are the team's own templates | None |
| 05 Call notes and coaching | The adviser corrects the call note and the course details in a form before anything is saved, and sends the email | One, to fill a fixed schema |
| 06 Consultation outcome and alternative entry | Admissions approve or send back the completion evidence | None |
| 07 Scheduling mode | A manager switches the mode on and sets its rules | None |
| 08 Enrolment handover | The adviser approves documents and payment terms before the agreement is sent | One, to summarise the notes |
| 09 Error handler | The admissions manager reads the alert | None |

## From the published diagrams to nodes

The portfolio page has two system maps. Each box is listed with where it lives here.

| Box on the first map | Where it is here |
|---|---|
| New email, call or webinar event | 02 `Shared enquiry inbox`, `Adviser inbox`; 03 `Find missed first calls`; 04 `Get registrants`; 05 `Dialpad transcript ready` |
| Find the HubSpot contact and owning adviser | 01 `Find contact`, `Get owner` |
| Combine contact history with current course dates, cutoffs and webinars | 01 `Get recent notes`, `Get current cohorts`, `Get upcoming webinars`, `Build context bundle` |
| Prepare the next communication or task | 02 `Draft reply`, `Check dates against the sheet`; 05 `Extract call record`, `Check extraction against the sheet` |
| Adviser checks it | 02 ends at `Create review task for owner`; 05 `Ask adviser to review call note` |
| Place the contact in the matching follow-up sequence | 03 `Enrol in recovery sequence`; 04 `Enrol in attended sequence`, `Enrol in missed-webinar sequence` |
| Prepare notes, email and next tasks | 05 `Fill the follow-up email template`, `Save call note and email draft`, `Update contact properties`, `Create follow-up task`; 06 `Build next tasks from the outcome`, `Create tasks` |
| Track preparatory course completion | 06 `Preparatory course completed?` |
| Admissions checks completion evidence | 06 `Ask Admissions to check completion evidence` |
| Managed follow-up queue | 07, below |
| Adviser confirms enrolment | 08 `Enrolment confirmed in HubSpot` |
| Prepare agreement, payment details and student record | 08 `Build enrolment record` through `Fill handover document` |
| Person checks documents and payment terms | 08 `Adviser checks documents and terms` |
| Student Services receives the handover | 08 `Send agreement for signature` through `Create task for Student Services` |

| Box on the second map | Where it is here |
|---|---|
| Manager activates the scheduling mode | 07 `Manager switches the mode on or off` |
| Read open, second-call and third-call contacts | 07 `Get open, second-call and third-call contacts` |
| Apply due-date rules and manager priorities | 07 `Plan today's queue` |
| Create HubSpot tasks and fixed Google Calendar blocks | 07 `Create queue task`, `Block the call slot` |
| Was the task completed? | 07 `Plan today's queue`, from the contact's queue date and last-contacted date |
| Update the lead status and next due action | 07 `Update lead status and next due date` |
| Return unfinished work to the queue | 07 `Plan today's queue`; unfinished contacts sort first |

## The workflows

### 01 Contact and course context

![Canvas of workflow 01 after a run](img/01-contact-and-course-context.png)

- **Starts when** another workflow calls it, once per person, with an email address, a phone number or a HubSpot ID.
- **Does** find the contact and their adviser in HubSpot, read their last five notes, read the cohort and webinar tabs of the team's sheet, and return one bundle.
- **Rule:** `Build context bundle` keeps cohorts for the person's programme and region whose application cutoff has not passed, and webinars still to come. The cutoff day itself still counts, in UTC.

### 02 Enquiry draft

![Canvas of workflow 02 after a run](img/02-enquiry-draft.png)

- **Starts when** mail arrives in the shared enquiry inbox or an adviser's inbox.
- **Does** skip automated mail, fetch context through workflow 01, read the team's playbook from Confluence, have a model draft a reply, check the draft's dates, and save the draft on the HubSpot contact with a task for its owner.
- **Rule:** `Check dates against the sheet` flags any date in the draft that is not a start date, cutoff or webinar date from the sheet. It reads dates written in full, such as 2 November 2026, which the prompt requires. A date in another form is not checked.
- **Person:** the adviser. Mail from an unknown sender is labelled for a person to triage.

In the original, the playbook was produced once by running a corpus of earlier
email conversations through Gemini. It was kept in Confluence and read from
there by n8n. `fixtures/playbook.md` is a synthetic stand-in.

### 03 Missed first call

![Canvas of workflow 03 after a run](img/03-missed-first-call.png)

- **Starts when** a call of type "1st call" with the outcome "No answer" is logged in HubSpot. The HubSpot trigger has no call event, so the workflow checks every five minutes.
- **Does** find the call's contact, start the recovery sequence as the owning adviser, move the contact to second call, and create the next call task.
- **Rule:** `Work out the next call date` picks the next working day. Only a contact whose status is still open goes through, so finding the same call twice does nothing.

### 04 Webinar follow-up

![Canvas of workflow 04 after a run](img/04-webinar-follow-up.png)

- **Starts when** it is 8am on a working day.
- **Does** read the webinars and registrants from the team's sheet, place people who attended in one sequence and people who registered and did not attend in another, give the adviser a task for each attendee, and stamp the row.
- **Rule:** `Pick registrants to follow up` keeps registrants of a webinar held yesterday who have not been followed up. A registration is never treated as attendance.

### 05 Call notes and coaching

![Canvas of workflow 05 after a run](img/05-call-notes-and-coaching.png)

- **Starts when** Dialpad reports that a call transcript is ready. The event's signature is verified, and calls under five minutes are ignored.
- **Does** fetch the transcript, measure the conversation, have a model fill a fixed schema, check what the model returned, write a coaching row, and send the adviser a prefilled form. After the adviser submits, it fills the team's follow-up email template, saves the note with the email draft beneath it on the HubSpot contact, and writes the course details to the contact's properties.
- **Rules:** `Measure speaker turns` counts turns and words for adviser and prospect from the speaker on each transcript line, and carries Dialpad's own talk time alongside. `Check extraction against the sheet` keeps a course detail only if the business really has it: a start date the course sheet offers this person, a payment plan that exists, and a study mode, delivery and university partner that belong to that cohort. Anything else is dropped and marked in the draft. `Fill the follow-up email template` fills the template's variables from the reviewed details, the cohort's fee and cutoff, and the course outline, timetable and fee sheet listed for that course. If a variable is left without a value, the note says so in place of the email.
- **Person:** the adviser, who corrects the note and the details before they become part of the customer record, and who sends the email. The workflow never sends it.

The contact properties are the course, start date, payment plan, education
level, study mode, delivery method and university partner. Only those with a
value are sent, so a detail the call did not cover never blanks what HubSpot
already holds. The original kept study mode and delivery in one property; they
are two here, as on the course sheet. No model writes the email.

`fixtures/transcript.json` is a synthetic call in the shape Dialpad returns.
`fixtures/follow-up-email-template.md` is the template, which the workflow
reads from a Google Doc.

### 06 Consultation outcome and alternative entry

![Canvas of workflow 06 after a run](img/06-consultation-outcome.png)

- **Starts when** an adviser records a consultation outcome, or changes the status of an applicant's preparatory courses, in HubSpot.
- **Does** turn the outcome into a lead status and dated tasks. When preparatory courses are marked complete, it sends Admissions the adviser's notes and waits for approve or send back.
- **Rule:** `Build next tasks from the outcome` is a fixed table: four outcomes, each with its status and tasks. An applicant who is not proceeding gets no task.
- **Person:** Admissions. The alternative route is a completion check: the applicant has finished the designated preparatory courses or has not.

### 07 Scheduling mode

![Canvas of workflow 07 after a run](img/07-scheduling-mode.png)

- **Starts when** a manager submits the form, which saves the settings, and then at 7am on each working day.
- **Does** read each adviser's open, second-call and third-call contacts, plan the day, and create a HubSpot task and a fifteen-minute calendar block for each queued call.
- **Rule:** `Plan today's queue` works in the adviser's timezone. A contact queued on the last working day and contacted since moves on one step; one that was not contacted returns to the queue and sorts first; the rest follow the manager's chosen order; the daily capacity caps the list.
- **Person:** the manager, who switches the mode on and sets the capacity, order and start time. While it is on, the adviser does not choose when these calls happen.

The picture shows the daily run. The manager's form is a second trigger and runs on its own.

### 08 Enrolment handover

![Canvas of workflow 08 after a run](img/08-enrolment-handover.png)

- **Starts when** the adviser sets the contact's enrolment as confirmed in HubSpot.
- **Does** build the enrolment record, create the agreement as a DocuSign draft and the first invoice as a Xero draft, have a model turn the adviser's notes into a handover document, and wait. After approval it sends the agreement, adds the student to the register and the cohort calendar, updates HubSpot and passes the contact to Student Services.
- **Rule:** `Build enrolment record` takes the fee from the sheet and turns the payment plan into dated amounts. Instalments fall on the start day each month, or on the last day of a shorter month.
- **Person:** the adviser approves the documents and payment terms by email before anything reaches the student or Student Services. A send-back creates one task and stops.

### 09 Error handler

![Canvas of workflow 09 after a run](img/09-error-handler.png)

- **Starts when** any of the other workflows fails.
- **Does** email the admissions manager the workflow, the node and the error.

## Run it

Built and tested on n8n 2.42.3. Nothing here needs a credential.

### Open one workflow

In a running n8n, start a new workflow, open the menu at the top right and
choose **Import**, then **From file**, and pick a file from `workflows/`.
**From URL** also works, with the raw address of a file, for example:

```
https://raw.githubusercontent.com/fridai-dot-dev/ai-engineering-exhibits/main/20-n8n-admissions-automation/workflows/02-enquiry-draft.json
```

Press **Execute workflow**, then click any node to see what it received and
returned.

- Nodes show a missing-credential warning. A run does not need credentials, because every node that calls out is pinned.
- A workflow imported this way gets a new ID. It still runs, because a pinned parent uses the pinned result and does not call workflow 01. What it loses is its links to workflow 01 and to the error handler.

### Import all nine with their links intact

n8n 2.42.3 needs Node 24 or later. From this folder:

```bash
npx n8n@2.42.3 start
# Create the local owner account at http://localhost:5678, then in a second terminal:
npx n8n@2.42.3 import:workflow --separate --input=workflows/
```

The command keeps each workflow's ID, so the calls to workflow 01 and the
error handler point at the right workflows. Open 01 to run it on its own data.

### Check everything at once

```bash
node scripts/verify.mjs
```

It starts a fresh n8n, imports the files, runs every workflow from each
trigger, and fails unless every run succeeds, every node executes, every
expression resolves and each rule node returns the output in `expected/`. The
first start takes a few minutes while n8n prepares its database.

## What a run proves, and what it does not

`node scripts/verify.mjs` proves that the files import into n8n 2.42.3, that
the wiring and expressions resolve, that every branch runs, and that the rules
give the stated output for the synthetic cases. Node parameters were also
checked against the node definitions that n8n release ships.

Pressing Execute in the editor shows less than the script does. A pinned node
does not execute, so n8n never evaluates the expressions in its settings. The
script covers that: in the copy it imports, it puts a Set node beside each
pinned node, holding that node's expressions, so n8n evaluates them on the
same items. The check fails if one errors or comes back empty. It cannot tell
whether a value that resolves is the right one; the rule outputs in
`expected/` are what pin values.

It does not prove that HubSpot, Dialpad, Confluence, DocuSign, Xero, Gmail or
Google accept the requests. Those are written against each vendor's
documentation and are never sent here.

## Choices made in the rebuild

| Topic | In the rebuild | Basis |
|---|---|---|
| Where the playbook lives | A Confluence page, read whole into the prompt | As built |
| How the playbook was made | One Gemini pass over earlier email conversations, outside n8n | As built |
| What starts the missed-call workflow | A HubSpot call of type "1st call" with the outcome "No answer" | As built |
| Transcript and talk time | Both supplied by Dialpad | As built |
| Adviser and prospect compared | By number of turns and words per turn, from the transcript's speakers | As built |
| How n8n learns of a logged call | A check every five minutes | Simplest fit |
| Adviser inboxes | One Gmail trigger per mailbox | Simplest fit |
| Draft on the record with the owner tagged | A note owned by the contact's adviser, plus a review task | Simplest fit |
| Unknown senders and callers | Labelled or skipped for a person to triage | Simplest fit |
| Sequences | HubSpot's sequence enrolment, sent as the owning adviser | Simplest fit |
| Webinar attendance | Read from the team's sheet | Simplest fit |
| Contact properties filled from a call | Course, start date, payment plan, education level, delivery method and university partner | As built |
| Follow-up email after a consultation | The team's template, its variables filled from those properties: the right course outline, timetable and fees | As built |
| Call-note review | A prefilled form the adviser corrects | Simplest fit |
| Study mode and delivery | Two properties, as on the course sheet; one "Delivery method" property in the original | Simplest fit |
| Where the email template and the document links live | A Google Doc and a tab of the team's sheet | Simplest fit |
| When the follow-up email is filled | Whenever every detail it needs has a value, which in practice is after a consultation | Simplest fit |
| Coaching focus | One sheet row per month | Simplest fit |
| Completion evidence | The adviser's notes, shown to Admissions | Simplest fit |
| Switching the scheduling mode | An n8n form that writes a settings row | Simplest fit |
| Whether a queued call was attempted | The contact's queue date against HubSpot's last-contacted date | Simplest fit |
| Check on documents and payment terms | Approve or send back, by email | Simplest fit |
| Agreement | A DocuSign template, created as a draft and sent after approval | Simplest fit |
| Handover record | A Google Doc from a template, filled with the summary | Simplest fit |
| Finance step | A Xero contact and a draft invoice for the first payment | Simplest fit |
| Which model does what | Gemini for the long note history, OpenAI for drafting and extraction | Simplest fit |
| Checks on model output | Rule nodes comparing dates, plans and course details with the sheet | Added |
| Error handler, three tries on outbound calls | Workflow 09 and node settings | Added |
| Payment plans, education levels, deposit, task dates, slot length | Invented for the rebuild | Synthetic |
| People, property names, IDs, dates and prices | Invented | Synthetic |

## Files

```
workflows/   the nine n8n workflows, importable as they are
expected/    the output each rule node must produce
fixtures/    the synthetic playbook, call transcript and follow-up email template
img/         each canvas after a run
scripts/     verify.mjs and the list of runs it makes
```
