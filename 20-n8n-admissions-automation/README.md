# n8n Admissions Automation (rebuilt)

Four n8n workflows from the automation layer I built for the admissions
operation of a multi-region data education provider: the shared contact
lookup, the enquiry draft, the enrolment handover and the error handler. The
business account, with the outcomes, is on my portfolio:
[Automating admissions from first enquiry to student handover](https://bart.fridai.dev/briefs/iod-automation/).

Rebuilt in 2026 on current n8n from the documented design of a system I built
and ran from late 2024. The original workflows belong to the employer and
contain customer data. Everything here runs on synthetic data.

You can import the files and press Execute with no credentials. Every node
that calls a service or a model carries pinned synthetic output, and every
rule runs for real.

## How the pieces fit

```mermaid
flowchart LR
  E1["Email arrives in the shared inbox or an adviser's inbox"] --> W02["02 Enquiry draft"]
  E2["Adviser confirms an enrolment in HubSpot"] --> W08["08 Enrolment handover"]
  E3["Any workflow fails"] --> W09["09 Error handler"]
  W02 -->|calls| W01["01 Contact and course context"]
  W08 -->|calls| W01
  W01 --- S1["HubSpot, Google Sheets"]
  W02 --- S2["Confluence, OpenAI, HubSpot, Gmail"]
  W08 --- S3["DocuSign, Xero, Gemini, Google Docs, Sheets and Calendar, HubSpot"]
  W02 --> G1{{"Adviser reads the draft and sends it"}}
  W08 --> G2{{"Adviser checks documents and payment terms"}}
  W09 --> S4["Email to the admissions manager"]
```

## From the published diagrams to nodes

| Box on the portfolio page | Where it is here |
|---|---|
| New email event | 02: `Shared enquiry inbox`, `Adviser inbox` |
| Find the HubSpot contact and owning adviser | 01: `Find contact`, `Get owner` |
| Combine contact history with current course dates, cutoffs and webinars | 01: `Get recent notes`, `Get current cohorts`, `Get upcoming webinars`, `Build context bundle` |
| Prepare the next communication or task | 02: `Get playbook`, `Draft reply`, `Check dates against the sheet`, `Save draft on the contact` |
| Adviser checks it | 02 ends at `Create review task for owner`. It has no send step |
| Adviser confirms enrolment | 08: `Enrolment confirmed in HubSpot` |
| Prepare agreement, payment details and student record | 08: `Build enrolment record` through `Fill handover document` |
| Person checks documents and payment terms | 08: `Adviser checks documents and terms` |
| Student Services receives the handover | 08: `Send agreement for signature` through `Create task for Student Services` |

## The workflows

### 01 Contact and course context

![Canvas of workflow 01 after a run](img/01-contact-and-course-context.png)

- **Starts when** another workflow calls it, once per person, with an email address, a phone number or a HubSpot ID.
- **Does** find the contact and their adviser in HubSpot, read their last five notes, read the cohort and webinar tabs of the team's sheet, and return one bundle.
- **Rule:** `Build context bundle` keeps cohorts for the person's programme and region whose application cutoff has not passed, and webinars still to come. The cutoff day itself still counts, in UTC.
- **Model:** none. **Person:** none.

### 02 Enquiry draft

![Canvas of workflow 02 after a run](img/02-enquiry-draft.png)

- **Starts when** mail arrives in the shared enquiry inbox or an adviser's inbox.
- **Does** skip automated mail, fetch context through workflow 01, read the team's playbook from Confluence, have a model draft a reply, check the draft's dates, and save the draft on the HubSpot contact with a task for its owner.
- **Rule:** `Check dates against the sheet` flags any date in the draft that is not a start date, cutoff or webinar date from the sheet. It reads dates written in full, such as 2 November 2026, which the prompt requires. A date in another form is not checked.
- **Model:** one call, to write the draft.
- **Person:** the adviser. The workflow has no send step. Mail from an unknown sender is labelled for a person to triage.

In the original, the playbook was produced once by running a corpus of earlier
email conversations through Gemini. It was kept in Confluence and read from
there by n8n. `fixtures/playbook.md` is a synthetic stand-in.

### 08 Enrolment handover

![Canvas of workflow 08 after a run](img/08-enrolment-handover.png)

- **Starts when** the adviser sets the contact's enrolment as confirmed in HubSpot.
- **Does** build the enrolment record, create the agreement as a DocuSign draft and the first invoice as a Xero draft, have a model turn the adviser's notes into a handover document, and wait. After approval it sends the agreement, adds the student to the register and the cohort calendar, updates HubSpot and passes the contact to Student Services.
- **Rule:** `Build enrolment record` takes the fee from the sheet and turns the payment plan into dated amounts. Instalments fall on the start day each month, or on the last day of a shorter month.
- **Model:** one call, to write the handover summary from the notes.
- **Person:** the adviser approves the documents and payment terms by email before anything reaches the student or Student Services. A send-back creates one task and stops.

### 09 Error handler

![Canvas of workflow 09 after a run](img/09-error-handler.png)

- **Starts when** any of the other workflows fails.
- **Does** email the admissions manager the workflow, the node and the error.

## Run it

n8n 2.42.3 needs Node 24 or later.

```bash
npx n8n@2.42.3 start
# Create the local owner account at http://localhost:5678, then in a second terminal:
npx n8n@2.42.3 import:workflow --separate --input=workflows/
```

Open a workflow and press **Execute workflow**.

- Import with the command above, not the editor's file import. The editor assigns new IDs, which breaks the calls to workflow 01 and the link to the error handler.
- Nodes show a missing-credential warning. A run does not need credentials, because every node that calls out is pinned.
- A pinned parent does not call workflow 01. It uses the pinned result. Open 01 to run it on its own data.

To check everything at once:

```bash
node scripts/verify.mjs
```

It starts a fresh n8n, imports the files, runs every workflow from each
trigger, and fails unless every run succeeds, every node executes and each
rule node returns the output in `expected/`. The first start takes a few
minutes while n8n prepares its database.

## What a run proves, and what it does not

It proves that the files import into n8n 2.42.3, that the wiring and
expressions resolve, that every branch runs, and that the rules give the
stated output for the synthetic cases. Node parameters were also checked
against the node definitions that n8n release ships.

It does not prove that HubSpot, Confluence, DocuSign, Xero, Gmail or Google
accept the requests. Those are written against each vendor's documentation
and are never sent here.

## Choices made in the rebuild

| Topic | In the rebuild | Basis |
|---|---|---|
| Where the playbook lives | A Confluence page, read whole into the prompt | As built |
| How the playbook was made | One Gemini pass over earlier email conversations, outside n8n | As built |
| Adviser inboxes | One Gmail trigger per mailbox | Simplest fit |
| Draft on the record with the owner tagged | A note owned by the contact's adviser, plus a review task | Simplest fit |
| Unknown senders | Labelled in Gmail for a person to triage | Simplest fit |
| Check on documents and payment terms | Approve or send back, by email | Simplest fit |
| Agreement | A DocuSign template, created as a draft and sent after approval | Simplest fit |
| Handover record | A Google Doc from a template, filled with the summary | Simplest fit |
| Finance step | A Xero contact and a draft invoice for the first payment | Simplest fit |
| Which model does what | Gemini for the long note history, OpenAI for the short draft | Simplest fit |
| Date check on drafts | A rule node comparing the draft's dates with the sheet | Added |
| Error handler, three tries on outbound calls | Workflow 09 and node settings | Added |
| Payment plans and the deposit rule | Three plans and a ten percent deposit, invented for the rebuild | Synthetic |
| People, property names, IDs, dates and prices | Invented | Synthetic |

## Files

```
workflows/   the four n8n workflows, importable as they are
expected/    the output each rule node must produce
fixtures/    the synthetic playbook
img/         each canvas after a run
scripts/     verify.mjs and the list of runs it makes
```
