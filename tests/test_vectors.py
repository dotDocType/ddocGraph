import hashlib

import numpy as np
import pytest

from conftest import make_config
from ddocgraph import pipeline
from ddocgraph.errors import BuildError, EmbeddingError
from ddocgraph.extractors import REGISTRY
from ddocgraph.pipeline import run_build
from ddocgraph.roslyn_export import RoslynExport, Symbol
from ddocgraph.store import open_reader, read_meta, read_nodes, read_vector_rows

SCAN = {"include": ["**/*.cs"], "exclude": [], "test_globs": [], "respect_gitignore": False}
URL = "http://embedder.invalid"


class FakeEmbedder:
    """Counts preflights apart from the texts sent to embed."""

    def __init__(self):
        self.dimensions = 3
        self.preflights = 0
        self.texts: list[str] = []
        self.down = False
        self.fails = lambda text: False
        self.error: Exception | None = None
        self.last_error: str | None = None
        self.size: int | None = None  # length of the vectors, when not the configured one

    async def preflight(self):
        self.preflights += 1
        if self.down:
            raise EmbeddingError(f"Embedding preflight failed for {URL}")

    async def embed(self, texts, kind):
        assert kind == "passage"
        if self.error is not None:
            raise self.error
        self.texts.extend(texts)
        return [
            None
            if self.fails(t)
            else np.arange(1, (self.size or self.dimensions) + 1, dtype=np.float32) * len(t)
            for t in texts
        ]


@pytest.fixture
def fake(monkeypatch):
    embedder = FakeEmbedder()

    def factory(config):
        embedder.dimensions = config.dimensions
        return embedder

    monkeypatch.setattr(pipeline, "HttpEmbedder", factory)
    return embedder


def _repo(tmp_path, count=3):
    root = tmp_path / "repo"
    root.mkdir()
    for i in range(count):
        (root / f"f{i}.cs").write_text(f"class F{i} {{}}")
    return root


def _section(**over):
    return {
        "url": URL,
        "dimensions": 3,
        "batch_size": 2,
        "max_concurrency": 1,
        "retry_attempts": 0,
        "timeout_seconds": 5,
        **over,
    }


def _config(tmp_path, root, embedding=True, **over):
    section = _section(**over) if embedding else None
    return make_config(tmp_path, root, scan=SCAN, embedding=section)


def _rows(config):
    with open_reader(config.storage.db_path) as conn:
        return {node_id: (text_hash, vec) for node_id, text_hash, vec in read_vector_rows(conn)}


def _meta(config):
    with open_reader(config.storage.db_path) as conn:
        return read_meta(conn)


def _rewrite(root, *names):
    for name in names:
        (root / name).write_text(f"class Changed {{ }} // {name}")


def test_build_without_embedding_section_writes_no_vectors_and_passes(tmp_path, fake):
    config = _config(tmp_path, _repo(tmp_path), embedding=False)
    report = run_build(config)
    assert report.status == "ok" and report.vectors == 0
    assert _rows(config) == {}
    assert fake.preflights == 0 and fake.texts == []


def test_vectors_written_and_normalised(tmp_path, fake):
    config = _config(tmp_path, _repo(tmp_path))
    report = run_build(config)
    assert report.status == "ok" and report.vectors == 3
    with open_reader(config.storage.db_path) as conn:
        nodes = {n.id: n for n in read_nodes(conn)}
    rows = _rows(config)
    assert set(rows) == set(nodes)
    for node_id, (text_hash, vec) in rows.items():
        node = nodes[node_id]
        text = "\n".join([node.name, node.path, node.module, str(node.type), node.summary])
        assert text in fake.texts
        assert text_hash == hashlib.sha256(text.encode("utf-8")).hexdigest()
        assert len(vec) == 3 * 4
        assert np.linalg.norm(np.frombuffer(vec, dtype="<f4")) == pytest.approx(1.0)
    assert _meta(config)["embedding_dimensions"] == "3"
    assert "embedding_source" in _meta(config)


def _declare(monkeypatch, *declared):
    """Make the `files` extractor also leave these (name, kind, file, line) as compiler symbols."""
    symbols = [Symbol(f"{i}", "A.csproj", name, name, name, kind, file, line)
               for i, (name, kind, file, line) in enumerate(declared)]
    real = REGISTRY["files"]

    def extract(ctx):
        ctx.roslyn = RoslynExport(symbols=symbols)
        return real(ctx)

    monkeypatch.setitem(REGISTRY, "files", extract)
    monkeypatch.setattr(pipeline.roslyn, "summary", lambda ctx: {})


def test_declared_names_join_the_embedded_text(tmp_path, fake, monkeypatch):
    _declare(
        monkeypatch,
        ("Total", "property", "f0.cs", 2), ("Save", "method", "f0.cs", 9), ("Save", "method", "f0.cs", 5),
        ("Load", "method", "f0.cs", 7), ("F0", "class", "f0.cs", 1), ("F0", "constructor", "f0.cs", 3),
        ("this[]", "indexer", "f0.cs", 4), ("Other", "class", "f1.cs", 1),
    )
    run_build(_config(tmp_path, _repo(tmp_path)))
    texts = {text.split("\n")[0]: text.split("\n") for text in fake.texts}
    # Types, then methods, then the rest, each name once and in line order; the summary stays last.
    assert texts["f0"][4:] == ["F0 Save Load Total", "class F0 {}"]
    assert texts["f1"][4:] == ["Other", "class F1 {}"]
    assert texts["f2"][4:] == ["class F2 {}"]


def test_declared_names_are_cut_at_a_whole_name(tmp_path, fake, monkeypatch):
    _declare(monkeypatch, *((f"Method{i:04}", "method", "f0.cs", i) for i in range(1, 500)))
    run_build(_config(tmp_path, _repo(tmp_path, count=1)))
    names = fake.texts[0].split("\n")[4]
    assert len(names) <= 1200 and names.split()[-1] == f"Method{len(names.split()):04}"


def test_unchanged_nodes_are_not_re_embedded(tmp_path, fake):
    config = _config(tmp_path, _repo(tmp_path))
    run_build(config)
    before = _rows(config)
    fake.texts.clear()
    report = run_build(config)
    assert report.status == "ok" and report.vectors == 3
    assert fake.texts == [] and fake.preflights == 2
    assert _rows(config) == before


def test_changed_file_re_embedded_only(tmp_path, fake):
    root = _repo(tmp_path)
    config = _config(tmp_path, root)
    run_build(config)
    before = _rows(config)
    fake.texts.clear()
    _rewrite(root, "f1.cs")
    assert run_build(config).vectors == 3
    assert len(fake.texts) == 1 and "f1.cs" in fake.texts[0]
    after = _rows(config)
    assert after["file:f0.cs"] == before["file:f0.cs"]
    assert after["file:f1.cs"][0] != before["file:f1.cs"][0]


def test_embedder_down_at_preflight_fails_build_and_keeps_live_db(tmp_path, fake):
    root = _repo(tmp_path)
    config = _config(tmp_path, root)
    run_build(config)
    before = config.storage.db_path.read_bytes()
    fake.down = True
    fake.texts.clear()
    _rewrite(root, "f0.cs")
    with pytest.raises(BuildError, match="preflight failed.*--no-embed"):
        run_build(config)
    assert fake.texts == []
    assert config.storage.db_path.read_bytes() == before
    assert not list(tmp_path.glob("*.building*"))


def test_embedder_fails_mid_build_below_coverage_fails_and_keeps_live_vectors(tmp_path, fake):
    root = _repo(tmp_path)
    config = _config(tmp_path, root)
    run_build(config)
    before = config.storage.db_path.read_bytes()
    _rewrite(root, "f0.cs", "f1.cs")
    fake.fails = lambda text: "f1.cs" in text
    fake.last_error = "HTTPStatusError: 422"
    report = run_build(config)
    assert report.status == "failed" and report.vectors == 2
    assert any("coverage" in reason and "HTTPStatusError: 422" in reason for reason in report.health)
    assert config.storage.db_path.read_bytes() == before


def test_wrong_size_vector_mid_build_is_a_build_error_and_keeps_live_db(tmp_path, fake):
    root = _repo(tmp_path)
    config = _config(tmp_path, root)
    run_build(config)
    before = config.storage.db_path.read_bytes()
    _rewrite(root, "f0.cs")
    fake.error = EmbeddingError("vector of length 2, expected 3")
    with pytest.raises(BuildError, match="length 2, expected 3"):
        run_build(config)
    assert config.storage.db_path.read_bytes() == before
    assert not list(tmp_path.glob("*.building*"))


def test_health_check_rejects_vectors_of_the_wrong_size(tmp_path, fake):
    root = _repo(tmp_path)
    config = _config(tmp_path, root)
    run_build(config)
    before = config.storage.db_path.read_bytes()
    _rewrite(root, "f0.cs")
    fake.size = 2
    report = run_build(config)
    assert report.status == "failed" and "1 vector(s) are not 12 bytes long" in report.error
    assert config.storage.db_path.read_bytes() == before


def test_all_failed_embeddings_never_swap(tmp_path, fake):
    root = _repo(tmp_path)
    config = _config(tmp_path, root)
    run_build(config)
    before = config.storage.db_path.read_bytes()
    fake.fails = lambda text: True
    report = run_build(config, force=True)
    assert report.status == "failed" and report.vectors == 0
    assert report.counters["pipeline"]["vectors_failed"] == 3
    assert config.storage.db_path.read_bytes() == before


def test_dimension_mismatch_fails_loudly(tmp_path, fake):
    root = _repo(tmp_path)
    run_build(_config(tmp_path, root))
    config = _config(tmp_path, root, dimensions=4)
    before = config.storage.db_path.read_bytes()
    fake.preflights = 0
    for embed in (True, False):
        with pytest.raises(BuildError, match=r"\b3\b.*\b4\b"):
            run_build(config, embed=embed)
    assert fake.preflights == 0
    assert config.storage.db_path.read_bytes() == before


def test_dimensions_may_change_while_no_vector_is_stored(tmp_path, fake):
    root = _repo(tmp_path)
    run_build(_config(tmp_path, root), embed=False)
    report = run_build(_config(tmp_path, root, dimensions=4))
    assert report.status == "ok" and report.vectors == 3


def test_dimension_mismatch_with_force_re_embeds_all(tmp_path, fake):
    root = _repo(tmp_path)
    run_build(_config(tmp_path, root))
    fake.texts.clear()
    config = _config(tmp_path, root, dimensions=4)
    report = run_build(config, force=True)
    assert report.status == "ok" and len(fake.texts) == 3
    assert {len(vec) for _, vec in _rows(config).values()} == {16}
    assert _meta(config)["embedding_dimensions"] == "4"


def test_force_re_embeds_unchanged_nodes(tmp_path, fake):
    config = _config(tmp_path, _repo(tmp_path))
    run_build(config)
    fake.texts.clear()
    report = run_build(config, force=True)
    assert len(fake.texts) == 3
    assert "vectors_carried_over" not in report.counters["pipeline"]


def test_embed_false_carries_over_existing_vectors(tmp_path, fake):
    root = _repo(tmp_path)
    config = _config(tmp_path, root)
    run_build(config)
    before = _rows(config)
    fake.texts.clear()
    fake.preflights = 0
    _rewrite(root, "f1.cs")
    report = run_build(config, embed=False)
    assert report.status == "ok" and report.vectors == 2
    assert report.counters["pipeline"] == {"vectors_carried_over": 2, "vectors_skipped": 1}
    assert report.samples["pipeline"]["vectors_skipped"] == ["file:f1.cs"]
    assert fake.texts == [] and fake.preflights == 0
    assert _rows(config) == {k: v for k, v in before.items() if k != "file:f1.cs"}


def test_unreadable_live_db_fails_the_build_and_force_replaces_it(tmp_path, fake):
    config = _config(tmp_path, _repo(tmp_path))
    db_path = config.storage.db_path
    db_path.write_bytes(b"not a database" * 100)
    with pytest.raises(BuildError) as excinfo:
        run_build(config)
    assert str(db_path) in str(excinfo.value)
    assert fake.preflights == 0
    assert db_path.read_bytes() == b"not a database" * 100
    assert run_build(config, force=True).status == "ok"
    assert len(_rows(config)) == 3


@pytest.mark.parametrize("change", [{"url": "http://other.invalid"}, {"task_passage": "p"}, {"model": "m"}])
def test_changed_embedding_source_re_embeds_all(tmp_path, fake, change):
    root = _repo(tmp_path)
    config = _config(tmp_path, root)
    run_build(config)
    old_source = _meta(config)["embedding_source"]
    changed = _config(tmp_path, root, **change)

    # Without embedding the rows are kept, together with the source that made them.
    fake.texts.clear()
    assert run_build(changed, embed=False).vectors == 3
    assert _meta(changed)["embedding_source"] == old_source

    report = run_build(changed)
    assert report.status == "ok" and len(fake.texts) == 3
    assert _meta(changed)["embedding_source"] != old_source


def test_embedding_source_stores_no_url(tmp_path, fake):
    config = _config(tmp_path, _repo(tmp_path))
    run_build(config)
    meta = _meta(config)
    assert len(meta["embedding_source"]) == 64
    assert not any("embedder.invalid" in value for value in meta.values())


def test_vector_counters_add_up(tmp_path, fake):
    root = _repo(tmp_path, 40)
    config = _config(tmp_path, root)
    first = run_build(config)
    assert first.counters["pipeline"] == {"vectors_embedded": 40}
    _rewrite(root, "f1.cs", "f2.cs")
    fake.fails = lambda text: "f2.cs" in text
    report = run_build(config)
    assert report.status == "ok" and report.vectors == 39
    assert report.counters["pipeline"] == {
        "vectors_carried_over": 38,
        "vectors_embedded": 1,
        "vectors_failed": 1,
    }
    assert report.samples["pipeline"]["vectors_failed"] == ["file:f2.cs"]
    with open_reader(config.storage.db_path) as conn:
        stored = dict(conn.execute("SELECT key, count FROM counters WHERE extractor='pipeline'"))
    assert stored == report.counters["pipeline"]


def test_removing_the_embedding_section_drops_vectors_and_passes(tmp_path, fake):
    root = _repo(tmp_path)
    run_build(_config(tmp_path, root))
    config = _config(tmp_path, root, embedding=False)
    report = run_build(config)
    assert report.status == "ok" and report.vectors == 0
    assert _rows(config) == {}
    assert not {"embedding_dimensions", "embedding_source"} & set(_meta(config))
    assert report.counters["pipeline"] == {"vectors_dropped": 3}
    assert "vectors_dropped" not in run_build(config).counters["pipeline"]
