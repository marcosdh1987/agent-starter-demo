"""Storage adapters for the application layer's persistence ports.

Small, boring implementations on purpose. The interesting decisions -- what gets
written down, what gets routed to a human -- live in ``domain`` and
``application``; these just put bytes somewhere.
"""
