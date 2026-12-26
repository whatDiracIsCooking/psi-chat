"""Tests for safe_filename() and config utilities."""

import pytest

from psi_chat.config import safe_filename


def test_safe_filename_normal():
    assert safe_filename("paper.pdf") == "paper.pdf"


def test_safe_filename_strips_directory():
    assert safe_filename("subdir/paper.pdf") == "paper.pdf"


def test_safe_filename_strips_traversal():
    assert safe_filename("../../etc/passwd.pdf") == "passwd.pdf"


def test_safe_filename_strips_leading_dot():
    assert safe_filename(".hidden.pdf") == "hidden.pdf"


def test_safe_filename_rejects_empty():
    with pytest.raises(ValueError):
        safe_filename("")


def test_safe_filename_rejects_dots_only():
    with pytest.raises(ValueError):
        safe_filename("...")


def test_safe_filename_preserves_underscores():
    assert safe_filename("my_paper_2024.pdf") == "my_paper_2024.pdf"
