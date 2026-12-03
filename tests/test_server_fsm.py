"""Unit tests for src/server_fsm.py adhering to docs/fsm_specification.md and docs/sequence_diagram.md."""

import socket
import unittest
from unittest.mock import MagicMock, patch
from src.protocol import MessageBuffer
from src.server_fsm import ClientSession, GameServer, ServerState
from src.game import PLAYER_1, PLAYER_2


class MockSocket:
    """Mock socket object to intercept sent bytes without network I/O."""

    def __init__(self):
        self.sent_data = bytearray()
        self.is_closed = False

    def sendall(self, data: bytes):
        if self.is_closed:
            raise OSError("Socket closed")
        self.sent_data.extend(data)

    def close(self):
        self.is_closed = True


class TestServerFSM(unittest.TestCase):
    """Test server state transitions, move processing, and error handling."""

    def setUp(self):
        self.server = GameServer(host="127.0.0.1", port=0)
        self.server.state = ServerState.WAITING_FOR_PLAYERS

        # Create mock client sessions
        self.mock_sock1 = MockSocket()
        self.mock_sock2 = MockSocket()

        self.session1 = ClientSession(self.mock_sock1, PLAYER_1)
        self.session2 = ClientSession(self.mock_sock2, PLAYER_2)

    def test_initial_state(self):
        srv = GameServer()
        self.assertEqual(srv.state, ServerState.INIT)

    def test_connect_player_1_then_player_2(self):
        self.server.client_1 = self.session1
        # Player 1 connects
        self.server.process_message(
            self.session1,
            {
                "msg_type": "CONNECT",
                "sender": "player_1",
                "timestamp": 1.0,
                "payload": {"player_name": "Alice"},
            },
        )
        self.assertEqual(self.server.state, ServerState.WAITING_FOR_PLAYER)

        buf1 = MessageBuffer()
        msgs1 = buf1.append(bytes(self.mock_sock1.sent_data))
        self.assertEqual(len(msgs1), 1)
        self.assertEqual(msgs1[0]["msg_type"], "CONNECTED")
        self.assertEqual(msgs1[0]["payload"]["waiting"], 1)

        # Player 2 connects
        self.server.client_2 = self.session2
        self.server.process_message(
            self.session2,
            {
                "msg_type": "CONNECT",
                "sender": "player_2",
                "timestamp": 2.0,
                "payload": {"player_name": "Bob"},
            },
        )
        self.assertEqual(self.server.state, ServerState.PLAYER_TURN)

        buf2 = MessageBuffer()
        msgs2 = buf2.append(bytes(self.mock_sock2.sent_data))
        # Player 2 receives CONNECTED, GAME_START, and STATE_UPDATE
        msg_types2 = [m["msg_type"] for m in msgs2]
        self.assertIn("CONNECTED", msg_types2)
        self.assertIn("GAME_START", msg_types2)
        self.assertIn("STATE_UPDATE", msg_types2)

    def test_out_of_turn_move_generates_error(self):
        self.server.client_1 = self.session1
        self.server.client_2 = self.session2
        self.server.state = ServerState.PLAYER_TURN
        self.server.game.active_turn = PLAYER_1

        # Player 2 attempts a move when it's Player 1's turn
        self.server.process_message(
            self.session2,
            {
                "msg_type": "MOVE",
                "sender": "player_2",
                "timestamp": 3.0,
                "payload": {"from": "", "to": "A1", "eliminate": ""},
            },
        )
        # Server must still be in PLAYER_TURN, and P2 receives ERROR
        self.assertEqual(self.server.state, ServerState.PLAYER_TURN)
        buf2 = MessageBuffer()
        msgs2 = buf2.append(bytes(self.mock_sock2.sent_data))
        self.assertTrue(any(m["msg_type"] == "ERROR" and m["payload"]["error"] == "OUT_OF_TURN" for m in msgs2))

    def test_valid_move_broadcasts_state_update(self):
        self.server.client_1 = self.session1
        self.server.client_2 = self.session2
        self.server.state = ServerState.PLAYER_TURN
        self.server.game.active_turn = PLAYER_1

        # Clear mock socket data
        self.mock_sock1.sent_data.clear()
        self.mock_sock2.sent_data.clear()

        # Player 1 makes valid placement at A1
        self.server.process_message(
            self.session1,
            {
                "msg_type": "MOVE",
                "sender": "player_1",
                "timestamp": 4.0,
                "payload": {"from": "", "to": "A1", "eliminate": ""},
            },
        )
        self.assertEqual(self.server.state, ServerState.PLAYER_TURN)
        self.assertEqual(self.server.game.active_turn, PLAYER_2)

        # Both clients receive STATE_UPDATE
        buf1 = MessageBuffer()
        msgs1 = buf1.append(bytes(self.mock_sock1.sent_data))
        self.assertTrue(any(m["msg_type"] == "STATE_UPDATE" for m in msgs1))

        buf2 = MessageBuffer()
        msgs2 = buf2.append(bytes(self.mock_sock2.sent_data))
        self.assertTrue(any(m["msg_type"] == "STATE_UPDATE" for m in msgs2))

    def test_player_forfeit_leads_to_game_over(self):
        self.server.client_1 = self.session1
        self.server.client_2 = self.session2
        self.server.state = ServerState.PLAYER_TURN

        self.mock_sock1.sent_data.clear()
        self.mock_sock2.sent_data.clear()

        # Player 1 forfeits
        self.server.process_message(
            self.session1,
            {
                "msg_type": "DISCONNECT",
                "sender": "player_1",
                "timestamp": 5.0,
                "payload": {"message": "Surrendered"},
            },
        )

        # Game resets to WAITING_FOR_PLAYERS after cleanup
        self.assertEqual(self.server.state, ServerState.WAITING_FOR_PLAYERS)

        # Check that GAME_OVER was sent to Player 2
        buf2 = MessageBuffer()
        msgs2 = buf2.append(bytes(self.mock_sock2.sent_data))
        self.assertTrue(any(m["msg_type"] == "GAME_OVER" and m["payload"]["winner"] == PLAYER_2 for m in msgs2))

    def test_reconnect_flow(self):
        self.server.client_1 = self.session1
        self.server.client_2 = self.session2
        self.session1.is_registered = True
        self.session2.is_registered = True
        self.server.state = ServerState.PLAYER_TURN

        # Play several moves to establish non-trivial game state
        self.server.process_message(
            self.session1,
            {
                "msg_type": "MOVE",
                "sender": "player_1",
                "timestamp": 1.0,
                "payload": {"from": "", "to": "A1", "eliminate": ""},
            },
        )
        self.server.process_message(
            self.session2,
            {
                "msg_type": "MOVE",
                "sender": "player_2",
                "timestamp": 2.0,
                "payload": {"from": "", "to": "B2", "eliminate": ""},
            },
        )
        self.server.process_message(
            self.session1,
            {
                "msg_type": "MOVE",
                "sender": "player_1",
                "timestamp": 3.0,
                "payload": {"from": "", "to": "A4", "eliminate": ""},
            },
        )

        # Clear buffers before disconnect
        self.mock_sock1.sent_data.clear()
        self.mock_sock2.sent_data.clear()

        # Simulate client 1 disconnect
        self.server._handle_client_disconnect(self.session1)
        self.assertEqual(self.server.state, ServerState.WAITING_FOR_RECONNECT)
        self.assertEqual(self.server.disconnected_player_id, PLAYER_1)

        # Player 2 should be notified of opponent disconnection
        msgs2_disc = MessageBuffer().append(bytes(self.mock_sock2.sent_data))
        self.assertTrue(
            any(
                m["msg_type"] == "ERROR" and m["payload"]["error"] == "OPPONENT_DISCONNECTED"
                for m in msgs2_disc
            )
        )
        self.mock_sock2.sent_data.clear()

        # Simulate reconnect via RECONNECT message
        mock_sock_reconn = MockSocket()
        reconn_session = ClientSession(mock_sock_reconn, "")
        self.server.process_message(
            reconn_session,
            {
                "msg_type": "RECONNECT",
                "sender": "client",
                "timestamp": 6.0,
                "payload": {"player_id": PLAYER_1},
            },
        )
        self.assertEqual(self.server.state, ServerState.PLAYER_TURN)
        self.assertIsNone(self.server.disconnected_player_id)

        # Verify game state was maintained on the server
        self.assertEqual(self.server.game.board["A1"], "player 1")
        self.assertEqual(self.server.game.board["B2"], "player 2")
        self.assertEqual(self.server.game.board["A4"], "player 1")
        self.assertEqual(self.server.game.player_1_unplaced, 7)
        self.assertEqual(self.server.game.player_2_unplaced, 8)
        self.assertEqual(self.server.game.active_turn, PLAYER_2)

        # Verify reconnected Player 1 received CONNECTED and STATE_UPDATE with maintained state
        msgs1_reconn = MessageBuffer().append(bytes(mock_sock_reconn.sent_data))
        self.assertTrue(
            any(
                m["msg_type"] == "CONNECTED"
                and m["payload"]["assigned_id"] == PLAYER_1
                and m["payload"]["waiting"] == 0
                for m in msgs1_reconn
            )
        )
        state_msgs1 = [m for m in msgs1_reconn if m["msg_type"] == "STATE_UPDATE"]
        self.assertEqual(len(state_msgs1), 1)
        p1_state = state_msgs1[0]["payload"]
        self.assertEqual(p1_state["next_turn"], PLAYER_2)
        self.assertEqual(p1_state["player_1_unplaced"], 7)
        self.assertEqual(p1_state["player_2_unplaced"], 8)
        self.assertEqual(p1_state["board"]["A1"], "player 1")
        self.assertEqual(p1_state["board"]["B2"], "player 2")
        self.assertEqual(p1_state["board"]["A4"], "player 1")

        # Verify remaining Player 2 ALSO received STATE_UPDATE broadcast with maintained state
        msgs2_reconn = MessageBuffer().append(bytes(self.mock_sock2.sent_data))
        state_msgs2 = [m for m in msgs2_reconn if m["msg_type"] == "STATE_UPDATE"]
        self.assertEqual(len(state_msgs2), 1)
        p2_state = state_msgs2[0]["payload"]
        self.assertEqual(p2_state, p1_state)

        # Verify gameplay can continue cleanly from maintained turn
        self.server.process_message(
            self.session2,
            {
                "msg_type": "MOVE",
                "sender": "player_2",
                "timestamp": 7.0,
                "payload": {"from": "", "to": "B4", "eliminate": ""},
            },
        )
        self.assertEqual(self.server.game.board["B4"], "player 2")
        self.assertEqual(self.server.game.active_turn, PLAYER_1)

    def test_reconnect_via_connect_message_preserves_state(self):
        """A client restarting and sending CONNECT during WAITING_FOR_RECONNECT must resume, not reset."""
        self.server.client_1 = self.session1
        self.server.client_2 = self.session2
        self.session1.is_registered = True
        self.session2.is_registered = True
        self.session1.player_name = "Alice"
        self.session2.player_name = "Bob"
        self.server.state = ServerState.PLAYER_TURN

        # Player 1 makes a move
        self.server.process_message(
            self.session1,
            {
                "msg_type": "MOVE",
                "sender": "player_1",
                "timestamp": 1.0,
                "payload": {"from": "", "to": "A1", "eliminate": ""},
            },
        )
        self.mock_sock1.sent_data.clear()
        self.mock_sock2.sent_data.clear()

        # Player 2 disconnects
        self.server._handle_client_disconnect(self.session2)
        self.assertEqual(self.server.state, ServerState.WAITING_FOR_RECONNECT)
        self.assertEqual(self.server.disconnected_player_id, PLAYER_2)
        self.mock_sock1.sent_data.clear()

        # Player 2 reconnects by sending CONNECT (as client.py does on restart)
        mock_sock2_reconn = MockSocket()
        reconn_session2 = ClientSession(mock_sock2_reconn, PLAYER_2)
        self.server.client_2 = reconn_session2
        self.server.process_message(
            reconn_session2,
            {
                "msg_type": "CONNECT",
                "sender": "client",
                "timestamp": 2.0,
                "payload": {"player_name": "Bob"},
            },
        )

        self.assertEqual(self.server.state, ServerState.PLAYER_TURN)
        self.assertIsNone(self.server.disconnected_player_id)

        # Game state must NOT be reset
        self.assertEqual(self.server.game.board["A1"], "player 1")
        self.assertEqual(self.server.game.player_1_unplaced, 8)
        self.assertEqual(self.server.game.player_2_unplaced, 9)
        self.assertEqual(self.server.game.active_turn, PLAYER_2)

        # Both clients must receive STATE_UPDATE with maintained state
        msgs1 = MessageBuffer().append(bytes(self.mock_sock1.sent_data))
        state1 = [m for m in msgs1 if m["msg_type"] == "STATE_UPDATE"]
        self.assertEqual(len(state1), 1)
        self.assertEqual(state1[0]["payload"]["board"]["A1"], "player 1")
        self.assertEqual(state1[0]["payload"]["next_turn"], PLAYER_2)

        msgs2 = MessageBuffer().append(bytes(mock_sock2_reconn.sent_data))
        self.assertTrue(
            any(
                m["msg_type"] == "CONNECTED"
                and m["payload"]["assigned_id"] == PLAYER_2
                and m["payload"]["waiting"] == 0
                for m in msgs2
            )
        )
        state2 = [m for m in msgs2 if m["msg_type"] == "STATE_UPDATE"]
        self.assertEqual(len(state2), 1)
        self.assertEqual(state2[0]["payload"]["board"]["A1"], "player 1")
        self.assertEqual(state2[0]["payload"]["next_turn"], PLAYER_2)

    def test_failed_reconnect_does_not_disrupt_waiting_state(self):
        self.server.client_1 = self.session1
        self.server.client_2 = self.session2
        self.server.state = ServerState.PLAYER_TURN

        self.server._handle_client_disconnect(self.session1)
        self.assertEqual(self.server.state, ServerState.WAITING_FOR_RECONNECT)

        # Wrong player_id in RECONNECT
        bad_sock = MockSocket()
        bad_session = ClientSession(bad_sock, "")
        self.server.process_message(
            bad_session,
            {
                "msg_type": "RECONNECT",
                "sender": "client",
                "timestamp": 10.0,
                "payload": {"player_id": PLAYER_2},
            },
        )
        msgs = MessageBuffer().append(bytes(bad_sock.sent_data))
        self.assertTrue(any(m["msg_type"] == "ERROR" and m["payload"]["error"] == "RECONNECT_FAILED" for m in msgs))

        # Disconnecting the failed unauthenticated socket must not end the match
        self.server._handle_client_disconnect(bad_session)
        self.assertEqual(self.server.state, ServerState.WAITING_FOR_RECONNECT)
        self.assertEqual(self.server.disconnected_player_id, PLAYER_1)

    def test_connect_while_game_in_progress_does_not_reset_game(self):
        self.server.client_1 = self.session1
        self.server.client_2 = self.session2
        self.server.state = ServerState.PLAYER_TURN
        self.server.process_message(
            self.session1,
            {
                "msg_type": "MOVE",
                "sender": "player_1",
                "timestamp": 1.0,
                "payload": {"from": "", "to": "A1", "eliminate": ""},
            },
        )
        self.mock_sock1.sent_data.clear()

        self.server.process_message(
            self.session1,
            {
                "msg_type": "CONNECT",
                "sender": "player_1",
                "timestamp": 2.0,
                "payload": {"player_name": "Alice"},
            },
        )
        self.assertEqual(self.server.state, ServerState.PLAYER_TURN)
        self.assertEqual(self.server.game.board["A1"], "player 1")
        msgs = MessageBuffer().append(bytes(self.mock_sock1.sent_data))
        self.assertTrue(any(m["msg_type"] == "ERROR" and m["payload"]["error"] == "INVALID_STATE" for m in msgs))

    def test_reconnect_via_connect_message_wrong_name_rejected(self):
        """A CONNECT during WAITING_FOR_RECONNECT with a non-matching name must be rejected."""
        self.server.client_1 = self.session1
        self.server.client_2 = self.session2
        self.session1.is_registered = True
        self.session2.is_registered = True
        self.session1.player_name = "Alice"
        self.session2.player_name = "Bob"
        self.server.state = ServerState.PLAYER_TURN

        # Play a move then disconnect Player 2 (Bob)
        self.server.process_message(
            self.session1,
            {
                "msg_type": "MOVE",
                "sender": "player_1",
                "timestamp": 1.0,
                "payload": {"from": "", "to": "A1", "eliminate": ""},
            },
        )
        self.mock_sock1.sent_data.clear()
        self.server._handle_client_disconnect(self.session2)
        self.assertEqual(self.server.state, ServerState.WAITING_FOR_RECONNECT)
        self.assertEqual(self.server.disconnected_player_id, PLAYER_2)

        # Stranger "Charlie" attempts to CONNECT -> must be rejected
        stranger_sock = MockSocket()
        stranger_session = ClientSession(stranger_sock, "")
        self.server.process_message(
            stranger_session,
            {
                "msg_type": "CONNECT",
                "sender": "client",
                "timestamp": 2.0,
                "payload": {"player_name": "Charlie"},
            },
        )
        msgs_stranger = MessageBuffer().append(bytes(stranger_sock.sent_data))
        self.assertTrue(
            any(m["msg_type"] == "ERROR" and m["payload"]["error"] == "RECONNECT_FAILED" for m in msgs_stranger)
        )
        self.assertEqual(self.server.state, ServerState.WAITING_FOR_RECONNECT)
        self.assertEqual(self.server.disconnected_player_id, PLAYER_2)

        # "Bob" reconnects with matching name -> succeeds and preserves state
        bob_sock = MockSocket()
        bob_session = ClientSession(bob_sock, "")
        self.server.process_message(
            bob_session,
            {
                "msg_type": "CONNECT",
                "sender": "client",
                "timestamp": 3.0,
                "payload": {"player_name": "Bob"},
            },
        )
        self.assertEqual(self.server.state, ServerState.PLAYER_TURN)
        self.assertIsNone(self.server.disconnected_player_id)
        self.assertEqual(self.server.game.board["A1"], "player 1")
        msgs_bob = MessageBuffer().append(bytes(bob_sock.sent_data))
        self.assertTrue(
            any(
                m["msg_type"] == "STATE_UPDATE" and m["payload"]["board"]["A1"] == "player 1"
                for m in msgs_bob
            )
        )

    def test_reconnect_timeout_default_is_60_seconds(self):
        srv = GameServer()
        self.assertEqual(srv.reconnect_timeout, 60.0)

    def test_reconnect_timeout_expires_after_60_seconds(self):
        self.server.client_1 = self.session1
        self.server.client_2 = self.session2
        self.session1.is_registered = True
        self.session2.is_registered = True
        self.server.state = ServerState.PLAYER_TURN

        with patch("src.server_fsm.time.monotonic", return_value=1000.0):
            self.server._handle_client_disconnect(self.session1)
            self.assertEqual(self.server.state, ServerState.WAITING_FOR_RECONNECT)
            self.assertEqual(self.server.reconnect_deadline, 1060.0)

        self.mock_sock2.sent_data.clear()

        # At 59.9s elapsed, still waiting
        with patch("src.server_fsm.time.monotonic", return_value=1059.9):
            self.assertFalse(self.server.check_reconnect_timeout())
            self.assertEqual(self.server.state, ServerState.WAITING_FOR_RECONNECT)
            self.assertEqual(len(self.mock_sock2.sent_data), 0)

        # At 60.0s elapsed, timeout expires -> remaining player wins by forfeit
        with patch("src.server_fsm.time.monotonic", return_value=1060.0):
            self.assertTrue(self.server.check_reconnect_timeout())

        self.assertEqual(self.server.state, ServerState.WAITING_FOR_PLAYERS)
        self.assertIsNone(self.server.reconnect_deadline)
        self.assertIsNone(self.server.disconnected_player_id)

        msgs2 = MessageBuffer().append(bytes(self.mock_sock2.sent_data))
        self.assertTrue(
            any(
                m["msg_type"] == "GAME_OVER"
                and m["payload"]["winner"] == PLAYER_2
                and "60s" in m["payload"]["message"]
                for m in msgs2
            )
        )

    def test_reconnect_before_timeout_clears_deadline(self):
        self.server.client_1 = self.session1
        self.server.client_2 = self.session2
        self.session1.is_registered = True
        self.session2.is_registered = True
        self.session1.player_name = "Alice"
        self.session2.player_name = "Bob"
        self.server.state = ServerState.PLAYER_TURN

        with patch("src.server_fsm.time.monotonic", return_value=2000.0):
            self.server._handle_client_disconnect(self.session1)
            self.assertEqual(self.server.reconnect_deadline, 2060.0)

        # Reconnect at +30s
        reconn_sock = MockSocket()
        reconn_session = ClientSession(reconn_sock, "")
        with patch("src.server_fsm.time.monotonic", return_value=2030.0):
            self.server.process_message(
                reconn_session,
                {
                    "msg_type": "CONNECT",
                    "sender": "client",
                    "timestamp": 2030.0,
                    "payload": {"player_name": "Alice"},
                },
            )

        self.assertEqual(self.server.state, ServerState.PLAYER_TURN)
        self.assertIsNone(self.server.reconnect_deadline)

        # Advancing past original 60s deadline must not expire
        with patch("src.server_fsm.time.monotonic", return_value=2100.0):
            self.assertFalse(self.server.check_reconnect_timeout())
            self.assertEqual(self.server.state, ServerState.PLAYER_TURN)


if __name__ == "__main__":
    unittest.main()
