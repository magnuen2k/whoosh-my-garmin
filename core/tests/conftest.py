import pytest

from whooshmygarmin import garmin


@pytest.fixture(autouse=True)
def pauses(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """Record Garmin lookup waits instead of sleeping, so tests stay fast."""
    waited: list[float] = []
    monkeypatch.setattr(garmin, "pause", waited.append)
    return waited
