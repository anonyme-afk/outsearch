from outsearch.config import Config
from outsearch.extraction.extractor import extract_html_static, markdown_to_text, normalize_markdown
from outsearch.indexing.semantic import SemanticIndex, chunk_text
from outsearch.private_data.engine import PrivateKnowledgeEngine


def test_extract_static_html() -> None:
    html = """
    <html><head><title>My Article</title><meta name="author" content="Alice"></head>
    <body><nav>Menu</nav><article><h1>My Article</h1>
    <p>This is a long paragraph about retrieval systems and how they rank documents.</p>
    <p>Another paragraph with enough text to be considered meaningful content by the extractor.</p>
    </article><footer>Footer</footer></body></html>
    """
    title, markdown, text, method = extract_html_static(html, "https://example.com/article")
    assert title
    assert len(text) > 50
    assert "retrieval" in text.lower()
    assert method in {"trafilatura", "readability", "html_fallback"}


def test_normalise_and_textify() -> None:
    assert normalize_markdown("a\n\n\n\nb  \n") == "a\n\nb"
    assert "link" in markdown_to_text("[link](https://example.com)")


def test_chunking_respects_size() -> None:
    text = ("Sentence about retrieval. " * 200).strip()
    chunks = chunk_text(text, max_chars=300, overlap=50)
    assert len(chunks) > 1
    assert all(len(chunk) <= 320 for chunk in chunks)


def test_semantic_index_roundtrip(tmp_path) -> None:
    index = SemanticIndex(data_dir=tmp_path, dimensions=128)
    index.add_document(doc_id="d1", title="Asyncio", text="Asyncio is a Python library for concurrency.", source="/docs/asyncio.md")
    index.add_document(doc_id="d2", title="Cooking", text="Baking bread requires flour and water.", source="/docs/cooking.md")
    hits = index.search("python concurrency", limit=5)
    assert hits
    assert hits[0].title == "Asyncio"
    index.save()
    reloaded = SemanticIndex(data_dir=tmp_path, dimensions=128)
    assert reloaded.document_count == 2
    assert reloaded.search("flour water", limit=1)[0].title == "Cooking"


def test_private_engine_respects_workspace_boundary(tmp_path, monkeypatch) -> None:
    cfg = Config()
    cfg.private.data_dir = str(tmp_path / "private")
    cfg.private.allowed_roots = (str(tmp_path / "docs"),)
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "note.md").write_text("# Note\n\nPrivate content about widgets.", encoding="utf-8")
    engine = PrivateKnowledgeEngine(cfg)
    result = engine.index_path(tmp_path / "docs" / "note.md")
    assert result.indexed_documents == 1
    hits = engine.search("widgets")
    assert hits and "widgets" in hits[0].text.lower()
    # Outside allowed roots must be rejected.
    outside = tmp_path / "outside.txt"
    outside.write_text("secret", encoding="utf-8")
    import pytest

    from outsearch.errors import SecurityError

    with pytest.raises(SecurityError):
        engine.index_path(outside)
