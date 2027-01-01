def dollars(cents):
    """Cents as people read them: 1250 is "$12.50"."""
    return f"${cents / 100:.2f}"
