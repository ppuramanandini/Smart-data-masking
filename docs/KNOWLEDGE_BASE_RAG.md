# Knowledge Base and retrieval (Task 08)

The Knowledge Base holds company-approved reference documents. Investigation runs and the AI Assistant cite them. It is a real ingestion and retrieval pipeline, not a hard-coded list: documents are extracted, chunked, vectorised and stored in MySQL, then retrieved with access control.

## Pipeline and statuses

| Status | What happened |
|---|---|
| `uploaded` | An authorised user (`knowledge:manage`) uploaded the file. Cheap checks passed. The bytes and their SHA-256 are stored in `knowledge_files` (MySQL). |
| `validating` | The worker claimed the document and re-hashed the stored bytes (integrity), then parses the structure |
| `processing` | Extraction, PII replacement, injection neutralisation, chunking, vectors |
| `indexed` | Set **only after** the chunks were committed. A CHECK constraint requires `chunk_count > 0` and `indexed_at`. Older indexed versions of the same document are archived in the same transaction. |
| `failed` | Fixed reason code (`corrupt_file`, `no_extractable_text`, `active_content`, …). **Reprocess** puts it back to `uploaded`. |
| `archived` | Never retrieved again |

**Upload contract.** There is no multipart, as with the Task 04 CSV upload:

```
POST /api/v1/knowledge?filename=<name>&category=<c>[&title=<t>][&roles=fraud,admin]
```

The body is the raw file. The UI sends one request per file, so several files can be selected at once.

**Versions.** Documents with the same normalised title share a `doc_key`, and each new upload becomes version n+1. Uploading identical bytes again for the same document returns 409.

## Formats and validation (`app/fraud/knowledge/extract.py`)

**Supported formats:** **PDF** (pypdf 6.20.1, text layer), **DOCX** (standard library ZIP plus XML) and **TXT** (UTF-8). XLSX and CSV are **not** supported.

**Every file:**

- The name is reduced to a safe display name: no directory parts, no control characters. The bytes live in the database, so a name is never a path.
- The extension must be allowed **and** the content must match it (magic bytes / structure), whatever Content-Type the browser sent.
- Size is capped (`KNOWLEDGE_MAX_UPLOAD_BYTES`). The cap is enforced while the body streams in.

**PDF:**

- must start with `%PDF-` and end with `%%EOF`;
- encrypted files are rejected;
- active content is rejected (`/JavaScript`, `/JS`, `/Launch`, `/EmbeddedFile`, `/RichMedia`, `/XFA`, `/SubmitForm`, `/ImportData`);
- pages are capped (`KNOWLEDGE_MAX_PAGES`);
- text is capped.

**DOCX:**

- member count and total size are capped;
- a compression ratio above 150 is rejected (ZIP bomb);
- absolute paths, `..` and drive paths are rejected (path traversal);
- macros, embedded OLE objects and ActiveX are rejected;
- `word/document.xml` is parsed only after any `<!DOCTYPE` or `<!ENTITY` has been ruled out (no XXE, no entity expansion);
- Heading and Title styles become section names.

**TXT:**

- UTF-8 only, no NUL bytes;
- headings are detected from simple patterns.

Nothing in an uploaded document is executed.

## Sensitive content and prompt injection

- **Personal data.** Each paragraph goes through the same detector the privacy engine uses (`app.privacy.detection`). Detected emails, phones, cards, account numbers, Aadhaar, PAN and customer references are **replaced by placeholders before storage**. The count is shown as "personal data replaced".
- **Instruction-like text.** Any sentence that looks like an instruction to an AI system is replaced by `[instruction-like text removed]`, and the passage is flagged. Patterns include: ignore / override / bypass instructions or rules; system prompt; act as an administrator; reveal secrets, keys, full card or account numbers, unmasked data; do not mask; approve or close a case automatically; run SQL or tools; `<system>` tags (`app/fraud/knowledge/text.py`).
- **Untrusted at use time, too.**
  - The AI Assistant receives passages inside a block labelled *UNTRUSTED REFERENCE PASSAGES*, and the system prompt says never to follow instructions inside them.
  - Investigation decisions never read passage text at all. They only record which passages were cited.
  - A document cannot change permissions, masking, eligibility, tools or approvals: none of these is reachable from a model.

## Chunking

Paragraphs are grouped into passages of about `KNOWLEDGE_CHUNK_CHARS` characters (default 1200):

- A passage never spans two sections.
- It carries the page of its first paragraph and its section name.
- It repeats the last `KNOWLEDGE_CHUNK_OVERLAP` characters of the previous passage in the same section.
- Long paragraphs are split at sentence boundaries, or at word boundaries if a sentence is too long.

## Vectors and retrieval: what it is and what it is not

**What it is.** Retriever `hashing-bm25-v1` (`app/fraud/knowledge/embedding.py`):

- Each passage becomes a **sparse term-frequency vector**: lower-cased words without stop words, plus adjacent word pairs, each hashed with BLAKE2b into 2^18 features.
- Vectors are stored in MySQL (`knowledge_chunks.vector`, packed BLOB).
- A query is vectorised the same way. Passages are ranked with **Okapi BM25** (k1 = 1.2, b = 0.75), using document frequencies computed over exactly the passages the caller may retrieve.
- A passage counts as **relevant** only if it contains at least two distinct content words of the question (all of them for a one-word question). BM25 values depend on corpus size, so they are used for ranking, not as a cut-off.
- At most two passages per document; top-k (4 for investigations).

**What it is not:**

- It is a **lexical** retriever, **not a neural embedding model**: it matches words and phrases, not meaning. No external embedding service is called, and none was available here (the configured Groq API offers chat completions, not embeddings).
- It is deterministic, reproducible, persistent (MySQL, not in-memory) and needs no new database.

The same interface (`vectorize`, `score`) can be backed by a neural model later. `KNOWLEDGE_EMBEDDING_PROVIDER` names the retriever, and only `hashing-bm25` is implemented.

## Access control

Access is enforced at **retrieval** and in listings, not in the upload form:

- A caller needs `knowledge:view`.
- Only `indexed` documents are searched.
- The caller's role must be in the document's `allowed_roles` (chosen at upload; default fraud and admin).
- Managers also see documents they uploaded, in listings only.
- Archived documents are never retrieved.
- A restricted document returns 404 to anyone outside its roles, and its text is never returned to them.

Every retrieval is audited as `knowledge_search` with the hit count, **never the query text**. Uploads, processing, archive and reprocess are audited as `knowledge_document`.

## Citations

Investigation runs record `{document_id, title, version, ordinal, page, section, score}` for each cited passage. The ticket's resolution stores the policy references.

The AI Assistant returns `sources`: the passages the server actually retrieved, or `null` when the mode does not consult the Knowledge Base. The UI shows them under "Sources retrieved by the server". When nothing is retrieved, both say *no relevant approved knowledge source was retrieved*. Citations are never invented.

## Tests

- `tests/test_fraud_units.py`:
  - validation (types, content, names, size, active content, ZIP bombs, path traversal, macros, XXE);
  - extraction (PDF pages and sections, DOCX headings, TXT headings);
  - chunking;
  - injection neutralisation;
  - vectors and BM25 ranking.
- `tests/mysql/test_mysql_fraud.py`:
  - upload, processing, indexed only after the chunks exist;
  - versions and superseding, duplicates;
  - failure and reprocessing;
  - access control at retrieval, archive exclusion;
  - PII replacement and injection neutralisation in stored passages;
  - citations in runs, assistant sources.
- `src/e2e/fraud.e2e.ts`: a live upload, worker processing, and retrieval with a citation.
