"""Tests for status lifecycle enums and validated transitions."""

import pytest

from p500.autonomy.supervisor import (
    IllegalTransition,
    SystemStatus,
    TraderStatus,
    transition_system,
    transition_trader,
)


# ---------------------------------------------------------------------------
# SystemStatus transitions
# ---------------------------------------------------------------------------


class TestSystemTransitions:
    """Tests for legal and illegal SystemStatus transitions."""

    def test_booting_to_running(self):
        """BOOTING -> RUNNING is legal."""
        result = transition_system(SystemStatus.BOOTING, SystemStatus.RUNNING)
        assert result is SystemStatus.RUNNING

    def test_running_to_degraded(self):
        """RUNNING -> DEGRADED is legal."""
        result = transition_system(SystemStatus.RUNNING, SystemStatus.DEGRADED)
        assert result is SystemStatus.DEGRADED

    def test_running_to_halted(self):
        """RUNNING -> HALTED is legal."""
        result = transition_system(SystemStatus.RUNNING, SystemStatus.HALTED)
        assert result is SystemStatus.HALTED

    def test_degraded_to_running(self):
        """DEGRADED -> RUNNING is legal (recovery)."""
        result = transition_system(SystemStatus.DEGRADED, SystemStatus.RUNNING)
        assert result is SystemStatus.RUNNING

    def test_degraded_to_halted(self):
        """DEGRADED -> HALTED is legal."""
        result = transition_system(SystemStatus.DEGRADED, SystemStatus.HALTED)
        assert result is SystemStatus.HALTED

    def test_halted_to_booting(self):
        """HALTED -> BOOTING is legal (restart)."""
        result = transition_system(SystemStatus.HALTED, SystemStatus.BOOTING)
        assert result is SystemStatus.BOOTING

    def test_halted_to_running_illegal(self):
        """HALTED -> RUNNING is illegal (must go through BOOTING)."""
        with pytest.raises(IllegalTransition) as exc_info:
            transition_system(SystemStatus.HALTED, SystemStatus.RUNNING)
        assert exc_info.value.current is SystemStatus.HALTED
        assert exc_info.value.target is SystemStatus.RUNNING

    def test_booting_to_halted_illegal(self):
        """BOOTING -> HALTED is illegal."""
        with pytest.raises(IllegalTransition):
            transition_system(SystemStatus.BOOTING, SystemStatus.HALTED)

    def test_booting_to_degraded_illegal(self):
        """BOOTING -> DEGRADED is illegal."""
        with pytest.raises(IllegalTransition):
            transition_system(SystemStatus.BOOTING, SystemStatus.DEGRADED)

    def test_halted_to_degraded_illegal(self):
        """HALTED -> DEGRADED is illegal."""
        with pytest.raises(IllegalTransition):
            transition_system(SystemStatus.HALTED, SystemStatus.DEGRADED)

    def test_self_transition_illegal(self):
        """Self-transitions are illegal (no-op not allowed)."""
        with pytest.raises(IllegalTransition):
            transition_system(SystemStatus.RUNNING, SystemStatus.RUNNING)

    def test_exception_message_contains_states(self):
        """IllegalTransition message includes both state names."""
        with pytest.raises(IllegalTransition, match="HALTED.*RUNNING"):
            transition_system(SystemStatus.HALTED, SystemStatus.RUNNING)


# ---------------------------------------------------------------------------
# TraderStatus transitions
# ---------------------------------------------------------------------------


class TestTraderTransitions:
    """Tests for legal and illegal TraderStatus transitions."""

    def test_starting_to_active(self):
        """STARTING -> ACTIVE is legal."""
        result = transition_trader(TraderStatus.STARTING, TraderStatus.ACTIVE)
        assert result is TraderStatus.ACTIVE

    def test_starting_to_killed(self):
        """STARTING -> KILLED is legal."""
        result = transition_trader(TraderStatus.STARTING, TraderStatus.KILLED)
        assert result is TraderStatus.KILLED

    def test_active_to_paused(self):
        """ACTIVE -> PAUSED is legal."""
        result = transition_trader(TraderStatus.ACTIVE, TraderStatus.PAUSED)
        assert result is TraderStatus.PAUSED

    def test_active_to_shutting_down(self):
        """ACTIVE -> SHUTTING_DOWN is legal."""
        result = transition_trader(TraderStatus.ACTIVE, TraderStatus.SHUTTING_DOWN)
        assert result is TraderStatus.SHUTTING_DOWN

    def test_active_to_killed(self):
        """ACTIVE -> KILLED is legal."""
        result = transition_trader(TraderStatus.ACTIVE, TraderStatus.KILLED)
        assert result is TraderStatus.KILLED

    def test_paused_to_active(self):
        """PAUSED -> ACTIVE is legal (resume)."""
        result = transition_trader(TraderStatus.PAUSED, TraderStatus.ACTIVE)
        assert result is TraderStatus.ACTIVE

    def test_paused_to_shutting_down(self):
        """PAUSED -> SHUTTING_DOWN is legal."""
        result = transition_trader(TraderStatus.PAUSED, TraderStatus.SHUTTING_DOWN)
        assert result is TraderStatus.SHUTTING_DOWN

    def test_paused_to_killed(self):
        """PAUSED -> KILLED is legal."""
        result = transition_trader(TraderStatus.PAUSED, TraderStatus.KILLED)
        assert result is TraderStatus.KILLED

    def test_shutting_down_to_killed(self):
        """SHUTTING_DOWN -> KILLED is legal."""
        result = transition_trader(TraderStatus.SHUTTING_DOWN, TraderStatus.KILLED)
        assert result is TraderStatus.KILLED

    def test_killed_is_terminal(self):
        """KILLED is terminal -- no transitions out."""
        for target in TraderStatus:
            if target is TraderStatus.KILLED:
                continue
            with pytest.raises(IllegalTransition) as exc_info:
                transition_trader(TraderStatus.KILLED, target)
            assert exc_info.value.current is TraderStatus.KILLED

    def test_killed_to_active_illegal(self):
        """KILLED -> ACTIVE is explicitly illegal."""
        with pytest.raises(IllegalTransition) as exc_info:
            transition_trader(TraderStatus.KILLED, TraderStatus.ACTIVE)
        assert exc_info.value.current is TraderStatus.KILLED
        assert exc_info.value.target is TraderStatus.ACTIVE

    def test_killed_to_killed_illegal(self):
        """KILLED -> KILLED self-transition is illegal."""
        with pytest.raises(IllegalTransition):
            transition_trader(TraderStatus.KILLED, TraderStatus.KILLED)

    def test_shutting_down_to_active_illegal(self):
        """SHUTTING_DOWN -> ACTIVE is illegal."""
        with pytest.raises(IllegalTransition):
            transition_trader(TraderStatus.SHUTTING_DOWN, TraderStatus.ACTIVE)

    def test_starting_to_paused_illegal(self):
        """STARTING -> PAUSED is illegal (must go through ACTIVE first)."""
        with pytest.raises(IllegalTransition):
            transition_trader(TraderStatus.STARTING, TraderStatus.PAUSED)

    def test_exception_message_contains_states(self):
        """IllegalTransition message includes both state names."""
        with pytest.raises(IllegalTransition, match="KILLED.*ACTIVE"):
            transition_trader(TraderStatus.KILLED, TraderStatus.ACTIVE)


# ---------------------------------------------------------------------------
# IllegalTransition exception
# ---------------------------------------------------------------------------


class TestIllegalTransition:
    """Tests for the IllegalTransition custom exception."""

    def test_stores_current_and_target(self):
        """Exception stores current and target attributes."""
        exc = IllegalTransition(
            current=SystemStatus.HALTED,
            target=SystemStatus.RUNNING,
        )
        assert exc.current is SystemStatus.HALTED
        assert exc.target is SystemStatus.RUNNING

    def test_str_representation(self):
        """String representation includes state names."""
        exc = IllegalTransition(
            current=SystemStatus.HALTED,
            target=SystemStatus.RUNNING,
        )
        msg = str(exc)
        assert "HALTED" in msg
        assert "RUNNING" in msg
