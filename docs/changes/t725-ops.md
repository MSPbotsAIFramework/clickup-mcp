# T-725 spec-generated ClickUp tools

Source: ClickUp OpenAPI v2 + v3, table in `src/clickup_mcp/tools/generated_ops.py`.
Classes: 44 read, 45 restricted_read, 71 write, 47 high_risk (207 operations after the exclusions below).
All new tools need the explicit-grant header (`explicit.py`); old tools are unchanged.
`checklist_names.py` (an unregistered second-gate module) was removed.

## Skipped or excluded operations

| Operation | Reason |
|---|---|
| v3 `POST .../{entity_type}/{entity_id}/attachments` (multipart) | The client does not send multipart bodies. |
| v2 `POST /v2/task/{task_id}/attachment` | Covered by the old `clickup_attach_task_file`. |
| `clickup_v3_public_list_people_field_values` | Returns `value` for phone, email, currency and url people fields (personal data); the key-name filters cannot hide it. Excluded via `EXCLUDED`. |
| `clickup_v3_public_search_people_field_values` | Same reason. Excluded via `EXCLUDED`. |

## Deletes

A DELETE that answers 200 with no body is reported as outcome unknown ("may have been executed, check first", not retryable). Only a real 204 is success.
