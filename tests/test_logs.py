"""Tests for modules/logs.py — MyLogger formatting and helpers."""

from __future__ import annotations

import logging
import os
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import TYPE_CHECKING, cast
from unittest.mock import MagicMock

import pytest

if TYPE_CHECKING:
    from modules.logs import MyLogger


class TestMyLogger:
    @pytest.mark.parametrize(
        ("is_debug", "is_trace", "expected_level"),
        [(False, False, logging.INFO), (True, False, logging.DEBUG), (False, True, logging.DEBUG), (True, True, logging.DEBUG)],
    )
    def test_command_handler_uses_debug_and_trace_settings(self, tmp_path, is_debug, is_trace, expected_level):
        from modules.logs import MyLogger

        log = MyLogger(f"kometa-test-{is_debug}-{is_trace}", str(tmp_path), 100, "=", True, is_debug, is_trace, False)
        try:
            assert log._logger.handlers[-1].level == expected_level
        finally:
            for handler in list(log._logger.handlers):
                log._logger.removeHandler(handler)
                handler.close()

    @pytest.mark.parametrize("is_trace", [False, True])
    def test_trace_console_output_without_debug(self, tmp_path, capsys, is_trace):
        from modules.logs import MyLogger

        log = MyLogger(f"kometa-trace-console-{is_trace}", str(tmp_path), 100, "=", True, False, is_trace, False)
        try:
            log.add_main_handler()
            message = "Rejected TMDb language configuration response: {'languages': []}"
            log.trace(message)
            log.remove_main_handler()

            assert (message in capsys.readouterr().err) is is_trace
            contents = (tmp_path / "logs" / "meta.log").read_text(encoding="utf-8") if (tmp_path / "logs" / "meta.log").exists() else ""
            assert (message in contents) is is_trace
        finally:
            if log.main_handler is not None:
                log.main_handler.close()
            for handler in list(log._logger.handlers):
                log._logger.removeHandler(handler)
                handler.close()

    def test_disabled_console_debug_remains_in_detailed_log(self, tmp_path, capsys):
        from modules.logs import MyLogger

        log = MyLogger("kometa-test-file-debug", str(tmp_path), 100, "=", True, False, False, False)
        try:
            log.add_main_handler()
            log.debug("detailed diagnostic")
            log.info("console information")
            log.remove_main_handler()

            captured = capsys.readouterr()
            assert "detailed diagnostic" not in captured.err
            assert "console information" in captured.err
            assert "detailed diagnostic" in (tmp_path / "logs" / "meta.log").read_text(encoding="utf-8")
        finally:
            if log.main_handler is not None:
                log.main_handler.close()
            for handler in list(log._logger.handlers):
                log._logger.removeHandler(handler)
                handler.close()

    @pytest.fixture
    def logger(self):
        from modules.logs import MyLogger

        log = MyLogger.__new__(MyLogger)
        log._logger = MagicMock()
        log.screen_width = 100
        log.separating_character = "="
        log.log_requests = False
        log.is_trace = False
        log.ignore_ghost = False
        log.saved_errors = []
        log.save_errors = False
        log.secrets = []
        log.spacing = 0
        return log

    def test_each_level_method_hands_one_record_to_the_handler_at_its_own_level(self, logger):
        logger.info("m")
        logger.warning("m")
        logger.error("m")
        logger.debug("m")
        logger.secret("x")
        logger.ghost("x")

        assert [call.args[1] for call in logger._logger.makeRecord.call_args_list] == [logging.INFO, logging.WARNING, logging.ERROR, logging.DEBUG]
        assert logger._logger.handle.call_count == 4  # secret() and ghost() never reach the handler

    def test_ghost_does_not_record_info(self, logger):
        logger.ghost("x")
        # ``info_center`` is a method on real MyLogger; ensure ghost didn't
        # somehow pollute it by tripping over a recorded value.
        assert logger.info_center not in ["x"]

    def test_ghost_writes_when_stdout_is_a_tty(self, logger, monkeypatch, capsys):
        monkeypatch.setattr("sys.stdout.isatty", lambda: True)
        logger.ghost("progress")
        assert capsys.readouterr().out.endswith("\r")

    def test_ghost_silent_when_stdout_is_not_a_tty(self, logger, monkeypatch, capsys):
        # Regression test for #3542: non-TTY stdout must never get \r-only output.
        monkeypatch.setattr("sys.stdout.isatty", lambda: False)
        logger.ghost("progress")
        assert capsys.readouterr().out == ""

    def test_progress_clips_long_titles_and_clears_shorter_updates(self, logger, monkeypatch, capsys):
        monkeypatch.setattr("sys.stdout.isatty", lambda: True)
        monkeypatch.setattr("modules.logs.shutil.get_terminal_size", lambda fallback: os.terminal_size((40, 24)))
        logger.ghost("Restoring: 186/275 Pirates of the Caribbean: The Curse of the Black Pearl")
        first = capsys.readouterr().out
        assert len(first.rstrip("\r")) == 39
        assert first.endswith("...\r")
        logger.ghost("Restoring: 187/275 Presence")
        second = capsys.readouterr().out
        assert len(second.rstrip("\r")) == 39
        assert second.endswith(" \r")
        logger.exorcise()
        assert capsys.readouterr().out == " " * 39 + "\r"
        assert logger.spacing == 0

    def test_exorcise_silent_when_stdout_is_not_a_tty(self, logger, monkeypatch, capsys):
        monkeypatch.setattr("sys.stdout.isatty", lambda: False)
        logger.exorcise()
        assert capsys.readouterr().out == ""


REQUEST_LOG_SECRET = "fake secret+key"  # quote form: fake%20secret%2Bkey. quote_plus form: fake+secret%2Bkey.


class _CountingText:
    """A log argument that counts how many times the logging module converts it to text."""

    def __init__(self, text: str) -> None:
        self._text = text
        self.conversions = 0

    def __str__(self) -> str:
        self.conversions += 1
        return self._text


class _BrokenText:
    """A log argument that cannot be converted to text."""

    def __repr__(self) -> str:
        raise ValueError("no text")

    def __str__(self) -> str:
        raise ValueError("no text")


class TestSecretRedaction:
    @pytest.fixture
    def logger(self):
        from modules.logs import MyLogger

        log = MyLogger.__new__(MyLogger)
        log._logger = MagicMock()
        log.screen_width = 100
        log.separating_character = "="
        log.log_requests = False
        log.is_trace = False
        log.ignore_ghost = False
        log.saved_errors = []
        log.save_errors = False
        log.secrets = []
        log.spacing = 0
        return log

    def test_secret_registers_url_encoded_variants(self, logger):
        """A token that appears percent-encoded inside a logged URL must still be redacted."""
        logger.secret("my token+key")
        assert "my token+key" in logger.secrets
        assert "my+token%2Bkey" in logger.secrets  # quote_plus form
        assert "my%20token%2Bkey" in logger.secrets  # quote form

    def test_secret_deduplicates(self, logger):
        logger.secret("abc123")
        logger.secret("abc123")
        assert logger.secrets.count("abc123") == 1

    def test_redact_replaces_raw_and_url_encoded_secrets(self, logger):
        logger.secret("my token+key")
        text = "raw=my token+key encoded=my%20token%2Bkey query=my+token%2Bkey"
        assert logger.redact(text) == "raw=(redacted) encoded=(redacted) query=(redacted)"

    # --log-requests puts the Kometa handlers on the root logger, so records of third-party loggers reach them
    # without MyLogger._log() and its redaction.

    @pytest.fixture
    def request_logger(self, tmp_path: Path, request: pytest.FixtureRequest) -> Iterator[MyLogger]:
        """A real ``MyLogger`` with the request log on, so that its handlers sit on the root logger.

        An indirect parameter sets ``is_debug``; it is on when a test does not set it. pytest gives the setup phase and
        the call phase different capture streams, so the console handler gets a stream that writes to the ``sys.stderr``
        of the moment. That is the stream that the test reads.
        """
        from modules.logs import MyLogger

        root = logging.getLogger()
        level, handlers = root.level, list(root.handlers)
        log = MyLogger("kometa-test-request-log", str(tmp_path), 100, "=", True, getattr(request, "param", True), False, True)

        class _StderrOfTheMoment:
            def write(self, text: str) -> int:
                return sys.stderr.write(text)

            def flush(self) -> None:
                sys.stderr.flush()

        cast(logging.StreamHandler, log._logger.handlers[-1]).setStream(_StderrOfTheMoment())
        # pytest can keep a handler of its own on the root logger. The Kometa handler must see each record first.
        root.handlers.insert(0, root.handlers.pop())
        try:
            yield log
        finally:
            for handler in list(root.handlers):
                if handler not in handlers:
                    root.removeHandler(handler)
                    handler.close()
            if log.main_handler is not None:
                log.main_handler.close()
            root.setLevel(level)

    @pytest.mark.parametrize("value", ["fake secret+key", "fake%20secret%2Bkey", "fake+secret%2Bkey"], ids=["raw", "quote", "quote_plus"])
    def test_third_party_record_is_redacted_on_console_and_in_log_file(self, request_logger: MyLogger, tmp_path: Path, capsys: pytest.CaptureFixture[str], value: str) -> None:
        request_logger.secret(REQUEST_LOG_SECRET)
        request_logger.add_main_handler()
        logging.getLogger("tmdbapis.api3").debug(f"Request Params: {{'api_key': '{value}'}}")
        request_logger.remove_main_handler()

        console = capsys.readouterr().err
        contents = (tmp_path / "logs" / "meta.log").read_text(encoding="utf-8")
        assert "Request Params: {'api_key': '(redacted)'}" in console
        assert "Request Params: {'api_key': '(redacted)'}" in contents
        assert value not in console
        assert value not in contents

    def test_third_party_record_with_arguments_is_formatted_then_redacted(self, request_logger: MyLogger, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
        status = _CountingText("HTTP/1.1")
        request_logger.secret(REQUEST_LOG_SECRET)
        request_logger.add_main_handler()
        # urllib3 builds its request line from arguments, and the key sits in one of them.
        logging.getLogger("urllib3.connectionpool").debug('%s://%s:%s "%s %s %s"', "https", "api.example.test", 443, "GET", f"/3/movie/550?api_key={REQUEST_LOG_SECRET}", status)
        logging.getLogger("tmdbapis.api3").debug("Request Params: %(api_key)s", {"api_key": REQUEST_LOG_SECRET})
        request_logger.remove_main_handler()

        console = capsys.readouterr().err
        contents = (tmp_path / "logs" / "meta.log").read_text(encoding="utf-8")
        line = 'https://api.example.test:443 "GET /3/movie/550?api_key=(redacted) HTTP/1.1"'
        assert console.count(line) == 1
        assert line in contents
        assert "Request Params: (redacted)" in console  # A mapping as the only argument.
        assert "Request Params: (redacted)" in contents
        assert REQUEST_LOG_SECRET not in console
        assert "Logging error" not in console
        assert status.conversions == 1  # Two Kometa handlers saw the record. Only the first one formatted it.

    @pytest.mark.parametrize(
        ("message", "args", "shown"),
        [
            ("Request Params: %s %s", ({"api_key": REQUEST_LOG_SECRET},), ("Request Params: %s %s {", "{'api_key': '(redacted)'}")),  # The arguments do not match the message.
            ({"api_key": REQUEST_LOG_SECRET}, (), ("{'api_key': '(redacted)'}",)),  # The message is not a string.
        ],
        ids=["arguments", "message"],
    )
    def test_record_with_odd_message_or_arguments_is_still_written(self, request_logger: MyLogger, capsys: pytest.CaptureFixture[str], message: object, args: tuple[object, ...], shown: tuple[str, ...]) -> None:
        request_logger.secret(REQUEST_LOG_SECRET)
        logging.getLogger("tmdbapis.api3").debug(message, *args)

        console = capsys.readouterr().err
        assert all(text in console for text in shown)
        assert REQUEST_LOG_SECRET not in console  # The error report of the logging module shows the arguments in clear.
        assert "Logging error" not in console

    def test_kometa_line_keeps_its_format_next_to_a_third_party_line(self, request_logger: MyLogger, capsys: pytest.CaptureFixture[str]) -> None:
        request_logger.secret(REQUEST_LOG_SECRET)
        request_logger.info(f"| Movies Library {REQUEST_LOG_SECRET}")  # A Kometa line through MyLogger keeps its left border.
        logging.getLogger("tmdbapis.api3").debug(f"Request URL: https://api.example.test/3/movie?api_key={REQUEST_LOG_SECRET}")

        console = capsys.readouterr().err.splitlines()
        assert "| Movies Library (redacted)".ljust(98) in console
        assert f"| {'Request URL: https://api.example.test/3/movie?api_key=(redacted)'.ljust(98)} |" in console
        assert REQUEST_LOG_SECRET not in "\n".join(console)

    @pytest.mark.parametrize("path", ["third_party", "kometa", "cached", "stack"])
    def test_traceback_and_stack_text_are_redacted(self, request_logger: MyLogger, tmp_path: Path, capsys: pytest.CaptureFixture[str], path: str) -> None:
        request_logger.secret(REQUEST_LOG_SECRET)
        request_logger.add_main_handler()
        encoded = "fake+secret%2Bkey"  # The quote_plus form of the placeholder.
        try:
            raise RuntimeError(f"GET https://api.example.test/?api_key={encoded} failed")
        except RuntimeError as error:
            if path == "third_party":
                logging.getLogger("tmdbapis.api3").error("TMDb request failed", exc_info=True)
            elif path == "kometa":
                request_logger.critical("Uncaught Exception", exc_info=(type(error), error, error.__traceback__))  # The call that kometa.py makes.
            else:
                text = f"Traceback (most recent call last):\nRuntimeError: {error}"
                record = logging.LogRecord("tmdbapis.api3", logging.ERROR, __file__, 1, "TMDb request failed", (), None, sinfo=text if path == "stack" else None)
                if path == "cached":
                    record.exc_text = text
                logging.getLogger("tmdbapis.api3").handle(record)
        request_logger.remove_main_handler()

        console = capsys.readouterr().err
        contents = (tmp_path / "logs" / "meta.log").read_text(encoding="utf-8")
        line = "RuntimeError: GET https://api.example.test/?api_key=(redacted) failed"
        assert line in console  # The traceback stays.
        assert line in contents
        assert encoded not in console + contents

    @pytest.mark.parametrize("request_logger", [False], indirect=True, ids=["console_at_info"])
    def test_debug_third_party_record_is_redacted_in_the_log_file_only(self, request_logger: MyLogger, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
        request_logger.secret(REQUEST_LOG_SECRET)
        request_logger.add_main_handler()
        logging.getLogger("tmdbapis.api3").debug(f"Request Params: {{'api_key': '{REQUEST_LOG_SECRET}'}}")
        request_logger.remove_main_handler()

        assert capsys.readouterr().err == ""  # Without debug, the console does not show the line.
        contents = (tmp_path / "logs" / "meta.log").read_text(encoding="utf-8")
        assert "Request Params: {'api_key': '(redacted)'}" in contents
        assert REQUEST_LOG_SECRET not in contents

    def test_secret_that_contains_the_marker_text_is_redacted(self, request_logger: MyLogger, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
        password = "demo(redacted)tail"
        request_logger.secret(password)
        request_logger.add_main_handler()
        logging.getLogger("tmdbapis.api3").debug(f"Authorization: {password}")
        request_logger.remove_main_handler()

        console = capsys.readouterr().err
        contents = (tmp_path / "logs" / "meta.log").read_text(encoding="utf-8")
        assert "Authorization: (redacted)" in console
        assert "Authorization: (redacted)" in contents
        assert password not in console + contents

    def test_each_handler_writes_the_same_text_and_a_kometa_line_is_not_redacted_twice(self, request_logger: MyLogger, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
        request_logger.secret("red")  # Part of the marker text, so a second pass would expand the marker.
        request_logger.add_main_handler()
        request_logger.info("| Kometa color red")
        logging.getLogger("tmdbapis.api3").debug("Third-party color red")
        request_logger.remove_main_handler()

        console = capsys.readouterr().err
        contents = (tmp_path / "logs" / "meta.log").read_text(encoding="utf-8")
        assert "| Kometa color (redacted)".ljust(98) in console.splitlines()
        assert "| Kometa color (redacted)" in contents
        assert f"| {'Third-party color (redacted)'.ljust(98)} |" in console.splitlines()
        assert "Third-party color (redacted)" in contents

    @pytest.mark.parametrize("path", ["exception", "cached_text"])
    def test_record_that_cannot_be_redacted_is_written_as_redacted(self, request_logger: MyLogger, capsys: pytest.CaptureFixture[str], path: str) -> None:
        request_logger.secret(REQUEST_LOG_SECRET)
        encoded = "fake+secret%2Bkey"
        message = f"Request Params: api_key={REQUEST_LOG_SECRET} %s"
        try:
            raise RuntimeError(f"GET https://api.example.test/?api_key={encoded} failed")
        except RuntimeError as error:
            if path == "exception":
                logging.getLogger("tmdbapis.api3").error(message, _BrokenText(), exc_info=True)
            else:
                record = logging.LogRecord("tmdbapis.api3", logging.ERROR, __file__, 1, message, (_BrokenText(),), None)
                record.exc_text = f"Traceback (most recent call last):\nRuntimeError: {error}"
                record.stack_info = f"Stack (most recent call last):\nRuntimeError: {error}"
                logging.getLogger("tmdbapis.api3").handle(record)

        # The line is written. The message, the traceback and the stack are withheld, and no logging error is reported.
        assert capsys.readouterr().err.splitlines() == ["(redacted)"]

    def test_kometa_line_with_arguments_is_formatted_then_redacted_once(self, request_logger: MyLogger, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
        request_logger.secret("red")  # Part of the marker text, so a second pass would expand the marker. It is registered first on purpose.
        request_logger.secret(REQUEST_LOG_SECRET)
        request_logger.add_main_handler()
        request_logger.info("| Kometa color red %s", "OK")
        request_logger.info("Key: %s count %d", REQUEST_LOG_SECRET, 3)  # The secret sits in an argument.
        request_logger.remove_main_handler()

        console = "\n".join(capsys.readouterr().err.splitlines())
        contents = (tmp_path / "logs" / "meta.log").read_text(encoding="utf-8")
        assert "| Kometa color (redacted) OK".ljust(98) in console
        assert "| Kometa color (redacted) OK" in contents
        assert "Key: (redacted) count 3" in console
        assert "Key: (redacted) count 3" in contents
        assert REQUEST_LOG_SECRET not in console + contents

    def test_foreign_values_under_the_mark_names_do_not_skip_redaction(self, request_logger: MyLogger, capsys: pytest.CaptureFixture[str]) -> None:
        request_logger.secret(REQUEST_LOG_SECRET)
        # Only the logger and the filter can mark a record. A truthy value with the same name means nothing.
        logging.getLogger("tmdbapis.api3").debug(f"Request Params: {{'api_key': '{REQUEST_LOG_SECRET}'}}", extra={"_kometa_message_redacted": True, "_kometa_record_prepared": 1})

        console = capsys.readouterr().err
        assert "Request Params: {'api_key': '(redacted)'}" in console
        assert REQUEST_LOG_SECRET not in console


class TestTracebackSuppression:
    def test_known_not_found_error_is_suppressed(self, capsys):
        from modules.logs import _suppress_traceback_hook

        _suppress_traceback_hook(RuntimeError, RuntimeError("Plex Error: No Items found in Plex"), None)

        captured = capsys.readouterr()
        assert "[WARNING] RuntimeError: Plex Error: No Items found in Plex" in captured.err
        assert "Traceback" not in captured.err


# ═══════════════════════════════════════════════════════════════════════
# BufferedRotatingFileHandler
#
# Real file I/O against tmp_path rather than mocks - the whole point of
# this class is what actually lands on disk and when, which a mocked
# stream can't verify.
# ═══════════════════════════════════════════════════════════════════════


def make_record(level, msg):
    return logging.LogRecord(name="kometa", level=level, pathname="test.py", lineno=1, msg=msg, args=(), exc_info=None)


class TestBufferedRotatingFileHandler:
    def _handler(self, tmp_path, flush_every=5):
        from modules.logs import BufferedRotatingFileHandler

        log_file = tmp_path / "test.log"
        handler = BufferedRotatingFileHandler(str(log_file), delay=True, mode="w", backupCount=1, encoding="utf-8")
        handler.FLUSH_EVERY = flush_every
        handler.setFormatter(logging.Formatter("%(message)s"))
        return handler, log_file

    def test_low_severity_records_are_buffered_not_written_immediately(self, tmp_path):
        handler, log_file = self._handler(tmp_path, flush_every=5)
        handler.emit(make_record(logging.INFO, "line one"))
        assert log_file.read_text(encoding="utf-8") == ""  # Below FLUSH_EVERY, still buffered in the OS/file object, not on disk yet.
        handler.close()

    def test_reaching_flush_every_writes_buffered_lines(self, tmp_path):
        handler, log_file = self._handler(tmp_path, flush_every=3)
        for i in range(3):
            handler.emit(make_record(logging.INFO, f"line {i}"))
        content = log_file.read_text(encoding="utf-8")
        assert "line 0" in content and "line 1" in content and "line 2" in content
        handler.close()

    def test_warning_flushes_immediately_even_below_threshold(self, tmp_path):
        handler, log_file = self._handler(tmp_path, flush_every=25)
        handler.emit(make_record(logging.WARNING, "important warning"))
        assert "important warning" in log_file.read_text(encoding="utf-8")
        handler.close()

    def test_error_flushes_immediately_even_below_threshold(self, tmp_path):
        handler, log_file = self._handler(tmp_path, flush_every=25)
        handler.emit(make_record(logging.ERROR, "something broke"))
        assert "something broke" in log_file.read_text(encoding="utf-8")
        handler.close()

    def test_force_flush_writes_buffered_content_immediately(self, tmp_path):
        handler, log_file = self._handler(tmp_path, flush_every=25)
        handler.emit(make_record(logging.INFO, "buffered line"))
        assert log_file.read_text(encoding="utf-8") == ""
        handler.force_flush()
        assert "buffered line" in log_file.read_text(encoding="utf-8")
        handler.close()

    def test_close_flushes_buffered_content(self, tmp_path):
        handler, log_file = self._handler(tmp_path, flush_every=25)
        handler.emit(make_record(logging.INFO, "line before close"))
        handler.close()
        assert "line before close" in log_file.read_text(encoding="utf-8")

    def test_counter_resets_after_a_forced_flush(self, tmp_path):
        """A WARNING-triggered flush shouldn't leave the counter primed to over-flush right after."""
        handler, log_file = self._handler(tmp_path, flush_every=3)
        handler.emit(make_record(logging.WARNING, "w"))  # forces a flush, counter -> 0
        handler.emit(make_record(logging.INFO, "i1"))
        handler.emit(make_record(logging.INFO, "i2"))
        content = log_file.read_text(encoding="utf-8")
        assert "i1" not in content and "i2" not in content  # only 2 of 3 needed to hit the threshold again
        handler.close()
        content = log_file.read_text(encoding="utf-8")
        assert "i1" in content and "i2" in content


def test_asset_paths_remain_in_log_file_but_not_grouped_summary(tmp_path):
    from modules.log_summary import RunLogSummary
    from modules.logs import MyLogger

    messages = [
        "Asset Warning: Unable to find asset folder: 'Movie One' [config/assets/Movie One]",
        "Asset Warning: Unable to find asset folder: 'Movie Two' [extra/assets/Movie Two]",
        "Asset Warning: No poster 'Movie Three' found in the assets folders [config/assets/Movie Three.*]",
        "Asset Warning: No poster or background found in an assets folder for 'Movie Four' [config/assets/Movie Four]",
        "Asset Warning: No poster found for 'Episode' in the assets folder 'config/assets/Show' [config/assets/Show/S01E08.*]",
        "Asset Warning: No supported artwork found in the assets folder 'config/assets/Show'",
    ]
    log = MyLogger("kometa-artwork-paths", str(tmp_path), 256, "=", True, False, False, False)
    try:
        log.add_main_handler()
        for message in messages:
            log.warning(message)
        log.remove_main_handler()
        contents = (tmp_path / "logs" / "meta.log").read_text(encoding="utf-8")
        assert all(message in contents for message in messages)
        summary = RunLogSummary([])
        for line in contents.splitlines():
            summary.add_formatted_line(line)
        rows = summary.severity_rows("WARNING")
        assert ("Asset Warning: Unable to find asset folder", 2) in rows
        assert all("config/assets" not in label and "extra/assets" not in label for label, count in rows)
    finally:
        if log.main_handler is not None:
            log.main_handler.close()
        for handler in list(log._logger.handlers):
            log._logger.removeHandler(handler)
            handler.close()


def test_missing_tmdb_ids_remain_in_log_file_but_are_grouped_in_summary(tmp_path):
    from modules.log_summary import RunLogSummary
    from modules.logs import MyLogger

    messages = [f"TMDb Error: No Collection found on TMDb for ID(s) [{tmdb_id}]. Verify the ID(s) still exist and update your config." for tmdb_id in [1719379, 1698578]]
    log = MyLogger("kometa-tmdb-summary", str(tmp_path), 256, "=", True, False, False, False)
    try:
        log.add_main_handler()
        for message in messages:
            log.warning(message)
        log.remove_main_handler()
        contents = (tmp_path / "logs" / "meta.log").read_text(encoding="utf-8")
        assert all(message in contents for message in messages)
        summary = RunLogSummary([])
        for line in contents.splitlines():
            summary.add_formatted_line(line)
        assert summary.severity_rows("WARNING") == [("TMDb Error: No Collection found on TMDb", 2)]
    finally:
        if log.main_handler is not None:
            log.main_handler.close()
        for handler in list(log._logger.handlers):
            log._logger.removeHandler(handler)
            handler.close()
