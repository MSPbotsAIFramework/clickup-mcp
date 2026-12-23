# Generated read tools: review and write-once client

New read tools (all off by default; listed and run only with header `x-mspbots-explicit-tools: 1`):
38 plain reads of the ClickUp v2 and v3 API, plus the hand-written metadata lists and counts. Every description ends
with `[not yet tested with a live account]`.

Not registered (restricted reads, 26 generated operations): custom-field definitions, time entries (free-text notes),
chat messages and scheduled messages, doc page content, AI skills, OIDC user info, AI credit usage, people fields,
plus webhooks, skills by id and attachment listings from the earlier review. Write and delete operations are not
registered either (`SERVED = ("read",)`; to open them, change `SERVED` in `tools/generated.py` and
install the gateway change first).

Withheld from every generated read, at any depth: e-mail, phone, passwords, tokens, secrets, API keys, signed or
personal links (any key containing `url`, `link`, `avatar`, `thumbnail`, `profilepicture`), custom fields, cost,
price and rate figures. No tool takes a parameter that filters or sorts by them. `username` stays: ClickUp uses it
as the display name.

Paging: `limit` is 1 to 50 (larger values are refused before the call, so no row is skipped). A cut answer carries
`_how_to_continue` (cursor, page number, or "narrow with filters" when the endpoint has no paging).

Old write tools (names, parameters, descriptions and results unchanged on success):
- A create, update, delete or upload is sent once, never retried, and redirects are not followed.
- 429: "Not executed", `retryable: true`.
- Timeout, disconnect, 5xx or 3xx: "may have been executed, check first", code `outcome_unknown`, not retryable.
- Other 4xx: ClickUp's own reason is shown.
- `clickup_create_comment_with_image`: if the comment fails after the upload, the error names the uploaded attachment
  (`attachment_id`, `attachment_url`), says whether the comment was posted, and is no longer marked retryable
  (retrying the whole call would upload the file again). Changed from: retryable true.
- `clickup_attach_task_file` upload fixed: the retry loop referenced an undefined variable.
