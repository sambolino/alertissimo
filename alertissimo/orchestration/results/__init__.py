"""Result-view intent and pure presentation of already selected portfolios."""

from .models import ResultOrderSpec, ResultViewSpec


def apply_result_view(portfolios, view: ResultViewSpec, *, member_scope=None, identity_key=None):
    """Return an ordered tuple without changing membership, records or inputs.

    Each key needs exactly one matching record and a finite scalar. Missing or
    duplicate records are unknown (even equal duplicates). Incompatible scalar
    types within a key are unknown too. Unknowns sort last in either direction;
    survey/object identity breaks ties. No ordering leaves the input order intact.
    This helper performs no evidence calls, selection, latest ranking or refill.
    """
    import math
    from functools import cmp_to_key
    from alertissimo.orchestration.normalization import summary_object_identity
    from alertissimo.orchestration.normalization.predicate import _record_matches, _record_value

    items = tuple(portfolios)
    if view.order_by is None:
        return items
    columns = []
    for key in view.order_by:
        reference = key.reference
        values = []
        for item in items:
            portfolio = member_scope(item, reference.set_name) if member_scope is not None else item
            records = [record for record in portfolio.records
                       if _record_matches(record, reference, portfolio)] if portfolio is not None else []
            value = _record_value(records[0], reference, portfolio) if len(records) == 1 else None
            if (type(value) not in (int, float, str, bool)
                or isinstance(value, float) and not math.isfinite(value)):
                value = None
            values.append(value)
        families = {"number" if type(value) in (int, float) else type(value)
                    for value in values if value is not None}
        if len(families) > 1:
            values = [None] * len(items)
        columns.append((key.direction, values))
    identity_key = identity_key or summary_object_identity
    identities = [identity_key(item) or ("", "") for item in items]

    def compare(left, right):
        for direction, values in columns:
            a, b = values[left], values[right]
            if a is None or b is None:
                comparison = (a is None) - (b is None)
            else:
                comparison = (a > b) - (a < b)
                if direction == "desc":
                    comparison = -comparison
            if comparison:
                return comparison
        return (identities[left] > identities[right]) - (identities[left] < identities[right])

    return tuple(items[index] for index in sorted(range(len(items)), key=cmp_to_key(compare)))


__all__ = ["ResultOrderSpec", "ResultViewSpec", "apply_result_view"]
