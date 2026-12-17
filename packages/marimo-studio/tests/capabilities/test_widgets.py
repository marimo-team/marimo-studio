"""The widgets contract kit on `FakeWidgetChannel`."""

from __future__ import annotations

import pytest

from ..capabilities.widgets_support import (
    FakeWidgetChannel,
    WidgetChannelContract,
    WidgetKit,
)


class TestFakeWidgetChannel(WidgetChannelContract):
    @pytest.fixture
    def channel(self) -> FakeWidgetChannel:
        return FakeWidgetChannel()

    @pytest.fixture
    def kit(self, channel: FakeWidgetChannel) -> WidgetKit:
        return channel.kit()
