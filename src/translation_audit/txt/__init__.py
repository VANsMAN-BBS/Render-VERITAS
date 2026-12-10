"""TXT input support for Stage 10."""

from .reader import (
    CHAPTER_RULE_VERSION,
    PARAGRAPH_RULE_VERSION,
    DecodedText,
    TextChapter,
    TextParagraph,
    TxtDecodingError,
    TxtError,
    TxtParseError,
    TxtParsingTooLarge,
    detect_chapters,
    detect_encoding,
    extract_txt_book,
    read_text_file,
    split_paragraphs,
)

__all__ = [
    "CHAPTER_RULE_VERSION",
    "PARAGRAPH_RULE_VERSION",
    "DecodedText",
    "TextChapter",
    "TextParagraph",
    "TxtDecodingError",
    "TxtError",
    "TxtParseError",
    "TxtParsingTooLarge",
    "detect_chapters",
    "detect_encoding",
    "extract_txt_book",
    "read_text_file",
    "split_paragraphs",
]
