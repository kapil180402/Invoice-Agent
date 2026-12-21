"""Small helpers."""
from decimal import Decimal


def jsonable(obj):
    """Recursively turn Decimals into floats so the result can be stored/sent as JSON."""
    if isinstance(obj, Decimal):
        return float(obj)
    if isinstance(obj, dict):
        return {k: jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [jsonable(v) for v in obj]
    return obj
