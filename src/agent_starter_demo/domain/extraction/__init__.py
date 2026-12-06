"""Structured extraction: the schema, the semantic check, and the retry policy.

A JSON Schema guarantees shape. It does not guarantee sense. This package keeps
the two apart -- ``schemas`` describes the shape, ``validation`` checks the sense
and decides whether another attempt is worth making.

The retry *loop* belongs to the application layer, because running it needs a
model. Deciding whether to retry, and what feedback to send, does not.
"""
