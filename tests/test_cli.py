"""Unit tests for CLI parsing, DNS resolution handling, and ASCII rendering."""

import io
import logging
import socket
import sys
import unittest
from unittest.mock import MagicMock, patch

from client import (
    GameClient,
    parse_args as parse_client_args,
    prompt_player_name,
    resolve_server,
)
from src.protocol import MessageBuffer
from server import configure_logging, parse_args as parse_server_args
from src.cli_renderer import (
    COLOR_PLAYER_1,
    COLOR_PLAYER_2,
    COLOR_RESET,
    format_cell,
    render_board,
    render_status,
)


class TestCLIArguments(unittest.TestCase):
    """Test CLI argument parsing for client.py and server.py."""

    def test_server_valid_args(self):
        args = parse_server_args(["-p", "9000"])
        self.assertEqual(args.port, 9000)

    def test_server_missing_port(self):
        with self.assertRaises(SystemExit):
            with patch("sys.stderr", new=io.StringIO()):
                parse_server_args([])

    def test_client_valid_args(self):
        args = parse_client_args(["-i", "server.povolny.edu", "-p", "8080"])
        self.assertEqual(args.host, "server.povolny.edu")
        self.assertEqual(args.port, 8080)

    def test_client_missing_host(self):
        with self.assertRaises(SystemExit):
            with patch("sys.stderr", new=io.StringIO()):
                parse_client_args(["-p", "8080"])

    def test_client_missing_port(self):
        with self.assertRaises(SystemExit):
            with patch("sys.stderr", new=io.StringIO()):
                parse_client_args(["-i", "localhost"])


class TestDNSResolutionHandling(unittest.TestCase):
    """Test explicit DNS error catching and exit code 1 per docs/other_specifications.md."""

    def test_dns_success(self):
        with patch("socket.gethostbyname", return_value="127.0.0.1"):
            ip = resolve_server("localhost", 8080)
            self.assertEqual(ip, "127.0.0.1")

    def test_dns_failure_catches_gaierror_and_exits_with_code_1(self):
        with patch("socket.gethostbyname", side_effect=socket.gaierror("Name or service not known")):
            stderr_capture = io.StringIO()
            with patch("sys.stderr", stderr_capture):
                with self.assertRaises(SystemExit) as cm:
                    resolve_server("invalid.domain.test", 8080)

                # Exit status must be 1
                self.assertEqual(cm.exception.code, 1)

                # Check error message mentions router DNS configuration
                err_text = stderr_capture.getvalue()
                self.assertIn("Unable to resolve server hostname", err_text)
                self.assertIn("router DNS configuration", err_text)


class TestCLIRenderer(unittest.TestCase):
    """Test ASCII terminal board rendering."""

    def test_format_cell_with_color(self):
        board = {"A1": "player 1", "A4": "player 2", "A7": ""}
        self.assertEqual(format_cell(board, "A1"), f"{COLOR_PLAYER_1}(1){COLOR_RESET}")
        self.assertEqual(format_cell(board, "A4"), f"{COLOR_PLAYER_2}(2){COLOR_RESET}")
        self.assertEqual(format_cell(board, "A7"), "(·)")

    def test_format_cell_without_color(self):
        board = {"A1": "player 1", "A4": "player 2", "A7": ""}
        self.assertEqual(format_cell(board, "A1", use_color=False), "(1)")
        self.assertEqual(format_cell(board, "A4", use_color=False), "(2)")
        self.assertEqual(format_cell(board, "A7", use_color=False), "(·)")

    def test_render_board_structure(self):
        board = {"A1": "player 1", "G7": "player 2"}
        rendered = render_board(board)
        self.assertIn(f"{COLOR_PLAYER_1}(1){COLOR_RESET}", rendered)
        self.assertIn(f"{COLOR_PLAYER_2}(2){COLOR_RESET}", rendered)
        self.assertIn(f"A  {COLOR_PLAYER_1}(1){COLOR_RESET}", rendered)
        self.assertIn("G  (·)", rendered)

        rendered_plain = render_board(board, use_color=False)
        self.assertIn("A  (1)", rendered_plain)
        self.assertNotIn("\033[", rendered_plain)

    def test_render_status(self):
        payload = {
            "player_1_unplaced": 5,
            "player_1_eliminated": 1,
            "player_2_unplaced": 6,
            "player_2_eliminated": 0,
            "next_turn": "player_1",
        }
        status = render_status("player_1", "Bob", payload)
        self.assertIn("player_1", status)
        self.assertIn("YOUR TURN", status)
        self.assertIn("Unplaced = 5", status)
        self.assertIn(COLOR_PLAYER_1, status)
        self.assertIn(COLOR_PLAYER_2, status)


class TestClientNamePrompt(unittest.TestCase):
    """Test player name prompting when connecting to the server."""

    def test_prompt_player_name_rejects_empty_then_strips(self):
        with patch("builtins.input", side_effect=["", "   ", "  Alice  "]):
            with patch("sys.stdout", new=io.StringIO()):
                name = prompt_player_name()
        self.assertEqual(name, "Alice")

    def test_client_connect_prompts_for_name_and_sends_connect(self):
        mock_sock = MagicMock()
        with patch("client.resolve_server", return_value="127.0.0.1"):
            with patch("socket.socket", return_value=mock_sock):
                with patch("builtins.input", return_value="Alice"):
                    with patch("sys.stdout", new=io.StringIO()):
                        client = GameClient("localhost", 8080)
                        client.connect()

        self.assertEqual(client.player_name, "Alice")
        mock_sock.sendall.assert_called_once()
        sent_bytes = mock_sock.sendall.call_args[0][0]
        msgs = MessageBuffer().append(sent_bytes)
        self.assertEqual(len(msgs), 1)
        self.assertEqual(msgs[0]["msg_type"], "CONNECT")
        self.assertEqual(msgs[0]["payload"]["player_name"], "Alice")


class TestServerLogging(unittest.TestCase):
    """Test server console logging configuration."""

    def test_configure_logging_writes_info_to_console(self):
        root_logger = logging.getLogger()
        orig_handlers = list(root_logger.handlers)
        orig_level = root_logger.level
        stream = io.StringIO()
        try:
            configure_logging(stream=stream)
            fsm_logger = logging.getLogger("src.server_fsm")
            fsm_logger.info("Server started test log")
            output = stream.getvalue()
            self.assertIn("[INFO]", output)
            self.assertIn("Server started test log", output)
        finally:
            for handler in list(root_logger.handlers):
                root_logger.removeHandler(handler)
            for handler in orig_handlers:
                root_logger.addHandler(handler)
            root_logger.setLevel(orig_level)


class TestClientDisconnectVsSurrender(unittest.TestCase):
    """Ensure closing the client (Ctrl+C / EOF) disconnects without surrendering, while 'q' forfeits."""

    def _make_active_client(self):
        client = GameClient("localhost", 8080, player_name="Alice")
        client.sock = MagicMock()
        client.assigned_id = "player_1"
        client.is_running = True
        client.latest_state = {
            "next_turn": "player_1",
            "player_1_unplaced": 9,
            "player_1_eliminated": 0,
            "player_2_unplaced": 9,
            "player_2_eliminated": 0,
            "board": {},
        }
        return client

    def test_ctrl_c_during_move_prompt_disconnects_without_surrender(self):
        client = self._make_active_client()
        with patch("builtins.input", side_effect=KeyboardInterrupt):
            with patch("sys.stdout", new=io.StringIO()):
                client.prompt_for_move()

        self.assertFalse(client.is_running)
        client.sock.sendall.assert_not_called()

    def test_eof_during_move_prompt_disconnects_without_surrender(self):
        client = self._make_active_client()
        with patch("builtins.input", side_effect=EOFError):
            with patch("sys.stdout", new=io.StringIO()):
                client.prompt_for_move()

        self.assertFalse(client.is_running)
        client.sock.sendall.assert_not_called()

    def test_ctrl_c_during_run_loop_disconnects_without_surrender(self):
        mock_sock = MagicMock()
        client = GameClient("localhost", 8080, player_name="Alice")
        with patch("client.resolve_server", return_value="127.0.0.1"):
            with patch("socket.socket", return_value=mock_sock):
                with patch("select.select", side_effect=KeyboardInterrupt):
                    with patch("sys.stdout", new=io.StringIO()):
                        client.run()

        self.assertFalse(client.is_running)
        # Only CONNECT should have been sent, never DISCONNECT
        self.assertEqual(mock_sock.sendall.call_count, 1)
        sent_msgs = MessageBuffer().append(mock_sock.sendall.call_args[0][0])
        self.assertEqual(sent_msgs[0]["msg_type"], "CONNECT")
        mock_sock.close.assert_called_once()

    def test_explicit_forfeit_q_sends_disconnect_surrender(self):
        client = self._make_active_client()
        with patch("builtins.input", return_value="q"):
            with patch("sys.stdout", new=io.StringIO()):
                client.prompt_for_move()

        self.assertFalse(client.is_running)
        client.sock.sendall.assert_called_once()
        sent_msgs = MessageBuffer().append(client.sock.sendall.call_args[0][0])
        self.assertEqual(sent_msgs[0]["msg_type"], "DISCONNECT")
        self.assertEqual(sent_msgs[0]["payload"]["message"], "Player surrendered.")


if __name__ == "__main__":
    unittest.main()
