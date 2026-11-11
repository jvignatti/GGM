# GEARS: Modification Summary page fails for 160 documents

For: Agate Software (GEARS / IGX support)
From: Vermont SHSO grants team
Observed: 2026-11-02, grants.vermont.gov, normal logged-in user session
Full list of affected documents: `GEARS-MODSUM-ERROR-documents.csv` (same folder)

## The problem

For 160 documents, opening **Modification Summary** from the document's
left-hand menu shows "Error Processing Request — An error has occurred, please
contact support." with an Error ID.

The same documents work everywhere else. Their landing page, Status History,
Attachment Repository and **every individual form page** open normally and show
their data. Only the Modification Summary page fails.

The other 1,784 documents in the same session (grants, invoices and progress
reports) open their Modification Summary normally.

## How to reproduce

1. Log in to grants.vermont.gov.
2. Open the landing page of any document in the CSV, for example
   `TRCC-INV-Jan-2026-VDH-00076`.
3. Click **Modification Summary** in the left-hand menu.
4. The browser is sent from `/DocumentFramework/DocumentModificationSummary` to
   `/ErrorHandler?aspxerrorpath=/DocumentFramework/DocumentModificationSummary`.

It fails every time, not intermittently. The same documents failed overnight on
2026-11-01, on three runs on 2026-11-02, and on hand checks.

## Error IDs for your logs (one per affected group)

| Document | Organization | Time (ET) | Error ID |
|---|---|---|---|
| EDUC-2025-VTDMV-00018-LU0234 | Department of Motor Vehicles | 2026-11-02 13:47 | 56d70a0b-02a4-4bd5-bc70-0f21cce1fd3c |
| TRCC-INV-Feb-2026-AOT Employ-00057 | AOT Employee Grant Org | 2026-11-02 13:47 | da05a1b8-44cd-48cb-8cb5-452f1f41ed60 |
| TRCC-INV-Jan-2026-VDH-00076 | Vermont Department of Health | 2026-11-02 13:47 | 22cba3bd-81c1-4a7f-a068-861b8c5c1437 |
| EDUC-INV-Oct-2026-Milton-00012 | Town of Milton | 2026-11-02 13:48 | 82a4e2d2-a2d9-4457-a712-41dc4f0c1157 |
| EDUC-INV-May-2026-RCPS-00178 | Rutland City School District | 2026-11-02 13:48 | 69ccbc20-2f62-4a3b-b1c9-3bc35c46682e |

Each Error ID is one occurrence, not a property of the document: opening the
same document twice gives two IDs. TRCC-INV-Jan-2026-VDH-00076 also returned
`d6a70dbb-f73e-476e-ae38-de4be4a09a7b` on an earlier request the same minute.
Identify documents by their Document GUID (in the CSV); use the Error IDs only to
find the failures in the server log.

## Which documents fail

The failures follow the organization, not the date, status or grant program.

**Invoices (152).** Almost every invoice from four organizations fails. Every
other organization's invoices work.

| Organization | Invoices that work | Invoices that fail |
|---|---|---|
| Vermont Department of Health | 1 (`TRCC-INV-Dec-2026-VDH-00062`) | 71 |
| AOT Employee Grant Org | 0 | 36 |
| Town of Milton | 0 | 24 |
| Rutland City School District | 0 | 21 |
| All other organizations | 1,145 | 0 |

The failures are spread across EDUC and TRCC, FY2025 and FY2026. 150 are
Payment Processed and 2 are Program Administrator In Review.

**Grant agreements (8), all Department of Motor Vehicles:**
LU0234, LU0235, LU0236, LU0238, LU0239, LU0240, LU0241, LU0243. These are the EDUC
and EE agreements for FY2025 and FY2026.

Other DMV agreements work: the DRE FY2025/FY2026 agreements (LU0237, LU0242) and
all FY2027 agreements. All 117 DMV invoices work.

**Progress reports (QTRs).** None fail, including the QTRs from the same four
organizations.

## What we would like

1. Look up the Error IDs above and tell us what fails on the server for these
   documents.
2. Fix the Modification Summary for them, or tell us what in the documents'
   data causes it so it can be corrected.

We cannot work around this by reading the forms one at a time, because of the
second issue below.

## Second issue: opening a form page saves it

Opening some form pages records a save under the viewing user's account, even
when nothing was typed or clicked. It happens even when the page is fetched as
plain HTML with no scripts run. The form's "Last Saved" time and the
Modification Summary's "Last modified by" change to the viewer and the time the
page was opened.

On 2026-11-02 a read-only check opened form pages on three documents. These
forms now show a save by Jean Carlo Vignatti that nobody made deliberately:

| Document | Form | "Last saved" after viewing |
|---|---|---|
| EDUC-INV-Apr-2025-Vergennes -00167 (Payment Processed) | Financial Reimbursement | 11/2/2026 1:49:08 PM, then 1:52:28 PM |
| TRCC-INV-Jan-2026-VDH-00076 (Payment Processed) | Financial Reimbursement | 11/2/2026 1:50:56 PM |
| EDUC-2025-VTDMV-00018-LU0234 (Agreement Executed) | MOU Education Grant Agreement | 11/2/2026 1:52:01 PM |
| EDUC-2025-VTDMV-00018-LU0234 (Agreement Executed) | Education Grant Agreement | 11/2/2026 1:52:11 PM |

Other forms opened in the same check did **not** change. Examples are the
Vergennes invoice's Proof of Payment (still 7/31/2025) and 15 of the DMV
agreement's forms (still 2024–2025). The forms that save on view all seem to
contain calculated amounts or agreement text.

For the Vergennes invoice, all 106 field values are identical to a copy taken at
4:21 AM the same day, so only the "last saved" stamp changed. The VDH and DMV
documents cannot be checked the same way, because their Modification Summary is
the page that errors.

Please confirm whether a GET of `/DocumentFramework/DocumentForm` is meant to
save, and whether a viewer with read access can change "Last modified by" on a
paid invoice or an executed agreement.
