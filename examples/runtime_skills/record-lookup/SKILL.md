---
name: record-lookup
description: Find and explain records in the workspace. Use when the user asks what a record says, who owns it, what state it is in, or which records match a topic.
license: MIT
allowed-tools: search_records get_record
metadata:
  version: "1.0.0"
---

# Record lookup

Answer questions about records from the records themselves, never from memory.

1. Call `search_records` with the key terms of the question.
2. If nothing matches, say so plainly and stop. An empty search is an answer,
   not a failure to retry.
3. Call `get_record` on the best match to read it in full.
4. Answer in one or two sentences and cite the record id in square brackets,
   for example `[R-101]`.

Never guess a record id, and never describe a record you have not read.
