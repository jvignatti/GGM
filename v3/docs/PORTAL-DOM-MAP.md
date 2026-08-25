# Portal DOM Map — grants.vermont.gov (GEARS)

Every selector below was verified against the live portal on **2026-08-25** in a
read-only session. Anything not verified is marked *unverified*. When the vendor
changes the portal, this is the file to re-check first.

---

## 1. Authentication

| | |
|---|---|
| Base | `https://grants.vermont.gov` |
| Login page | `/IGXLogin/Index` — `/Account/Login` also works, via redirect |
| Fields | `#UserName`, `#Password` |
| Submit | `#btnLogin` |
| Success lands on | `/Dashboard?InMobile=False` |
| Credentials | Windows Credential Manager via `keyring`, service `grants.vermont.gov` |

The redirect chain `/Account/Login → /IGXLogin/Index → /Dashboard` is expected
portal behaviour, not a defect. One operational caveat: a `goto()` issued
immediately after clicking `#btnLogin` can be swallowed by the in-flight
redirect. Let the login settle before navigating.

---

## 2. AOT Application Search — the grant register source

**URL** `/CustomSearch?searchID=b484ec9e-ea0c-4acc-a6b6-b34955603b4e`
**Title** `AOT Application Search`

### 2.1 Search form

```
form#DocumentListSearch
  action = POST /CustomSearch/SearchTable?tableIdentifier=DocumentList
```

| Field | Note |
|---|---|
| `__RequestVerificationToken` | hidden, anti-forgery |
| `CustomSearch.SearchName` | hidden, `AOT Application Search` |
| `SearchID` | hidden, the GUID in the URL |
| `SearchParameters.Name` | text |
| `SearchParameters.Year` | text, defaults `2026` — does **not** filter by Sub Code; results span 2025/2026/2027 |
| `SearchParameters.DocumentTypeID` | select |
| `SearchParameters.StatusID` | select |
| `SearchParameters.OrganizationName` | text |
| `SearchParameters.PersonName` | text |

Run the search with `button.btn-primary:has-text('Search')`.

### 2.2 Results table

`table#DocumentList` — a **plain HTML table**. Not a Kendo grid: `div.k-grid`,
`[data-role='grid']` and `table.k-grid-table` all return zero. BeautifulSoup
parses it directly.

Columns, in order:

| # | Column |
|---|---|
| 0 | Grant Number |
| 1 | Organization |
| 2 | Grant Name |
| 3 | Status |
| 4 | Sub Code |
| 5 | Status Date |

### 2.3 Row cell structure — richer than the Excel export

```html
<td>
  <span id="DocumentList[0].Name">
    <a class="documentIdentifier"
       data-original-title="Project Title:&#10;Safe Streets"
       href="/DocumentFramework?documentGUID=8671…&sym=E7AE802C-9ABA-436C-9427-60E595888F5F">
      EDUC-2025-Milton-00001-GR1924
    </a>
  </span>
  <span hidden name="DocumentList[0].ObjectGUID">86713362-f7a9-4ab5-8c18-081a1c872881</span>
  <span hidden name="DocumentList[0].TooltipValue">Project Title:&#10;Safe Streets</span>
  <span hidden name="DocumentList[0].OrgGuid">ab260060-4f49-4623-bf28-43c35b9af57b</span>
</td>
```

Yield per row — **11 fields against the export's 6**:

| Field | Source |
|---|---|
| Grant Number | anchor text |
| Organization / Grant Name / Status / Sub Code / Status Date | cells 1–5 |
| **Landing Page** | `BASE + a[href]` |
| **Document GUID** | hidden span `…ObjectGUID` |
| **Org GUID** | hidden span `…OrgGuid` |
| **Project Title** | hidden span `…TooltipValue`, strip leading `Project Title:` |
| **Org Page** | cell 1's anchor, `/Organization/Index?keyID=…&sym=A0D…` |

> ⚠ **Parser trap.** The hidden spans live inside the same `<td>` as the anchor, so
> `td.get_text()` returns `"EDUC-2025-Milton-00001-GR1924 86713362-… ab260060-…"`.
> Read the anchor text for the grant number; `.decompose()` hidden spans before
> reading any other cell.

### 2.4 Pagination

```html
<div class="pagination text-center">
  <button alt="First Page"    onclick="getTablePage(this, 0)">…</button>
  <button alt="Previous Page" onclick="getPreviousTablePage(this)">…</button>
  <button alt="Page 1" class="active" onclick="getTablePage(this, 0)">1</button>
  <button alt="Page 2" onclick="getTablePage(this, 1)">2</button>
  …
  <button alt="Next Page" onclick="getNextTablePage(this)">…</button>
  <button alt="Last Page" onclick="getTablePage(this, N)">…</button>
</div>
```

- Buttons only — **no `href`**. A scraper must click, or POST the table endpoint.
- `getTablePage` is **0-indexed**; the button's `alt`/label is 1-indexed.
- Page size is **50 and fixed** — no page-size selector exists.
- Derive page count from `div.pagination button[alt^='Page ']`. Do not hardcode.

> ⚠ **Paging trap — this produced a silent wrong answer during the audit.**
> The pagination button gains `class="active"` **before** the AJAX row swap lands.
> Waiting on `.active` captures the *previous* page's rows and reports success:
> the page-4 capture returned page 3, giving 150 unique rows instead of 177 with
> no error raised.
>
> **Correct wait:** record the first data row's anchor text before the click, then
> poll until it changes. Do not trust `.active`; do not trust `networkidle` alone.

### 2.5 Navbar dropdown — not a data source

`ul.nav.navbar-nav … li.IGXdropdown-menu-item` also contains
`documentGUID` anchors. These are the logged-in user's recent/assigned documents,
**capped at 25**. Exclude them when parsing, or the register is polluted.

---

## 3. Grant landing page

`/DocumentFramework?documentGUID=<guid>&sym=E7AE802C-9ABA-436C-9427-60E595888F5F`

The `sym` value is constant across every document observed. Parameter order
varies between the portal's own links and `list_to_work.xlsx`, and the GUID case
differs (upper in the DOM, lower in the spreadsheet). Both are accepted.

Sub-windows on this page, per the existing scrapers (`master_scrape_v2.py`):

| Region | Selector |
|---|---|
| Container | `#auxNavContainer` |
| Invoices | `div.auxNavSubWindow[data-aux-nav-parent-id="5000008"]` |
| Quarterly reports | `div.auxNavSubWindow[data-aux-nav-parent-id="5000009"]` |
| Rows | `div.auxNavSubRow` inside `div.auxNavScrollable` |
| Row without `<a>` | a period heading — carry it forward as the current period |
| Row with `<a>` | `aria-label` is `"<number>: <status>"`; `href` is the sub-document URL |

*Unverified in this session — inherited from the existing scraper, which runs
successfully.* The budget fields read by `grants_full_scrape.py` have **not** yet
been re-verified against an amended grant.

---

## 4. Grant-number grammar

```
<TYPE>-<FY>-<Org>-<Seq>[-<GR|LU|MU><id>][-<amendment>]
```

| Segment | Values seen |
|---|---|
| TYPE | `EDUC`, `EE`, `DRE`, `TRCC` |
| Document id prefix | `GR` (77), `MU` (22), `LU` (15), or **absent** (63) |
| Amendment | `-1`, appended after the document id |

Verified rules across all 177 documents:

- A document has a `-(GR|LU|MU)####` id **if and only if** it is past execution.
  All 63 without one are `Application In Review` (60) or `Application Denied` (3);
  **zero** are `Agreement Executed`.
- Amendment regex: `-(?:GR|LU|MU)\d+-\d+$` (case-insensitive). Matching only
  `GR|MU` silently misses amendments on the 15 `LU` grants.
- The Grant Number contains **legitimate internal spaces**, e.g.
  `EDUC-2025-Vergennes -00016-GR1900-1`. Strip only leading/trailing whitespace;
  never collapse internal spaces.

> ⚠ **The Grant Number is not a stable key.** It changes when a grant is signed
> (`…-00001` → `…-00001-GR2031`) and again when amended (`…-GR2007` → `…-GR2007-1`).
> `Document GUID` is the candidate stable identifier — **not yet proven** to
> survive either transition. Until it is, treat the GUID as the key and the Grant
> Number as a display label.
