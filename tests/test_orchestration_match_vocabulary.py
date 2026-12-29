import pytest
from pydantic import ValidationError

from stored_ir_fixtures import stored_match


def test_stored_positional_match_does_not_accept_temporal_within_keyword():
    with pytest.raises(ValidationError, match="without a positive positional radius"):
        stored_match(predicate="position within 1arcsec")
