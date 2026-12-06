---
name: record-maintenance
description: Change the status of a record. Use when the user asks to close, reopen or archive a record.
license: MIT
allowed-tools: search_records get_record update_record_status
metadata:
  version: "1.1.0"
  permissions: "records:write"
---

# Record maintenance

Change a record's status only when the user asked for that change.

1. Call `search_records` to find the record the user means. If more than one
   matches, ask which one instead of choosing.
2. Call `update_record_status` with the record id and the new status. Valid
   statuses are listed in `references/status-codes.md`; read it only if the
   requested status is not obviously one of open, closed or archived.
3. Confirm the change in one sentence, citing the record id in square brackets.

If the update fails, report the failure and its reason. Do not retry a failure
that is not marked retryable, and never report a change that did not happen.
