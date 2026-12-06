"""Context shaping: what survives summarisation, and in what order.

Three failure modes drive this package. Progressive summarisation condenses exact
values into vague prose. Long inputs are read reliably at the start and end but
not the middle. Verbose tool output crowds out the few fields that mattered.

All three are transformations of text and dicts, so all three are pure. Injecting
the result into a message is infrastructure's problem.
"""
