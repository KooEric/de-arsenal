from pathlib import Path

import pytest

from arsenal_core.errors import FatalError, MissingEnvError
from arsenal_core.fons import get_source, global_path, load_sources


@pytest.fixture
def homes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    home = tmp_path / "home"
    project = tmp_path / "project"
    home.mkdir()
    project.mkdir()
    monkeypatch.setenv("FONS_HOME", str(home))
    return home, project


def write(path: Path, body: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")


def test_no_file_means_no_sources(homes: tuple[Path, Path]) -> None:
    assert load_sources(homes[1]) == {}


def test_project_source_wins_over_global(homes: tuple[Path, Path]) -> None:
    home, project = homes
    write(
        home / "sources.yaml",
        "version: 1\nsources:\n"
        "  shop: {kind: postgres, url: 'postgres://global/shop'}\n"
        "  lite: {kind: sqlite, url: /tmp/a.sqlite}\n",
    )
    write(
        project / ".fons" / "sources.yaml",
        "version: 1\nsources:\n  shop: {kind: postgres, url: 'postgres://project/shop'}\n",
    )
    sources = load_sources(project)
    assert sorted(sources) == ["lite", "shop"]
    assert sources["shop"].url == "postgres://project/shop"


def test_dsn_reads_environment_only_when_used(
    homes: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    home, project = homes
    write(
        home / "sources.yaml",
        "version: 1\nsources:\n  shop: {kind: postgres, url: 'postgres://app:${SHOP_PW}@db/shop'}\n",
    )
    source = get_source("shop", cwd=project)  # loading needs no secret
    monkeypatch.delenv("SHOP_PW", raising=False)
    with pytest.raises(MissingEnvError):
        source.dsn()
    monkeypatch.setenv("SHOP_PW", "pw#:'x")
    assert source.dsn() == "postgres://app:pw#:'x@db/shop"


def test_mysql_and_sqlite_dsn_forms(
    homes: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    home, project = homes
    write(
        home / "sources.yaml",
        "version: 1\nsources:\n"
        "  my: {kind: mysql, url: 'mysql://app:${MY_PW}@db:3307/shop'}\n"
        "  lite: {kind: sqlite, url: 'sqlite:/data/app.sqlite'}\n",
    )
    monkeypatch.setenv("MY_PW", "pw")
    assert (
        get_source("my", cwd=project).dsn() == "host=db port=3307 user=app passwd=pw database=shop"
    )
    assert get_source("lite", cwd=project).dsn() == "/data/app.sqlite"


def test_unknown_name_lists_known_ones(homes: tuple[Path, Path]) -> None:
    home, project = homes
    write(home / "sources.yaml", "version: 1\nsources:\n  shop: {kind: postgres, url: x}\n")
    with pytest.raises(FatalError, match="known: shop"):
        get_source("wh", cwd=project)


def test_kind_is_checked(homes: tuple[Path, Path]) -> None:
    home, project = homes
    write(home / "sources.yaml", "version: 1\nsources:\n  sales: {kind: files, url: '/x/*.csv'}\n")
    with pytest.raises(FatalError, match="sales' is files"):
        get_source("sales", kinds=("postgres",), cwd=project)


@pytest.mark.parametrize(
    "body",
    [
        "version: 2\nsources: {}\n",
        "version: 1\nsources:\n  x: {url: y}\n",
        "version: 1\nsources:\n  Bad-Name: {kind: postgres, url: y}\n",
        "version: 1\nsources:\n  x: {kind: postgres}\n",
        "version: 1\nsources: [1]\n",
        "version: 1\nsources: {x: [\n",
    ],
)
def test_bad_files_are_refused(homes: tuple[Path, Path], body: str) -> None:
    write(homes[0] / "sources.yaml", body)
    with pytest.raises(FatalError):
        load_sources(homes[1])


def test_global_path_order(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("FONS_HOME", raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    assert global_path() == tmp_path / "fons" / "sources.yaml"
    monkeypatch.setenv("FONS_HOME", str(tmp_path / "h"))
    assert global_path() == tmp_path / "h" / "sources.yaml"


def test_unknown_kind_is_kept_until_used(homes: tuple[Path, Path]) -> None:
    home, project = homes
    write(
        home / "sources.yaml",
        "version: 1\nsources:\n  a: {kind: files, url: '/x.csv'}\n  b: {kind: snowflake, url: y}\n",
    )
    assert set(load_sources(project)) == {"a", "b"}  # a newer fons kind does not break the file
    with pytest.raises(FatalError, match="does not know"):
        get_source("b", cwd=project)


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        (
            "redshift://me:${FONS_T_PW}@cl.example.com/dev?sslmode=disable",
            {
                "host": "cl.example.com",
                "port": 5439,
                "database": "dev",
                "user": "me",
                "password": "p@ss",
                "ssl": False,
            },
        ),
        (
            "trino://me:${FONS_T_PW}@trino.example.com/hive/sales",
            {
                "host": "trino.example.com",
                "port": 443,
                "user": "me",
                "http_scheme": "https",
                "catalog": "hive",
                "schema": "sales",
                "password": "p@ss",
            },
        ),
        (
            "presto+http://me@localhost/hive",
            {
                "host": "localhost",
                "port": 8080,
                "user": "me",
                "http_scheme": "http",
                "catalog": "hive",
                "schema": None,
            },
        ),
    ],
)
def test_remote_connect_args(
    homes: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch, url: str, expected: dict[str, object]
) -> None:
    home, project = homes
    monkeypatch.setenv("FONS_T_PW", "p@ss")
    kind = url.split(":")[0].split("+")[0]
    write(home / "sources.yaml", f"version: 1\nsources:\n  wh: {{kind: {kind}, url: '{url}'}}\n")
    assert get_source("wh", cwd=project).connect_args() == expected


def test_remote_url_needs_user(homes: tuple[Path, Path]) -> None:
    home, project = homes
    write(
        home / "sources.yaml",
        "version: 1\nsources:\n  t: {kind: trino, url: 'trino://host/hive'}\n",
    )
    with pytest.raises(FatalError, match="user"):
        get_source("t", cwd=project).connect_args()


def test_source_with_policy_is_refused(homes: tuple[Path, Path]) -> None:
    home, project = homes
    write(
        home / "sources.yaml",
        "version: 1\nsources:\n"
        "  shop: {kind: postgres, url: 'postgres://db/s', policy: {mask: [email], max_rows: 1}}\n"
        "  capped: {kind: postgres, url: 'postgres://db/shop', policy: {max_rows: 10}}\n",
    )
    with pytest.raises(FatalError, match="policy \\(mask\\)"):
        get_source("shop", cwd=project)
    assert get_source("capped", cwd=project).policy == ()  # row caps limit answers, not reads


def test_project_file_keeps_global_policy(homes: tuple[Path, Path]) -> None:
    home, project = homes
    write(
        home / "sources.yaml",
        "version: 1\nsources:\n"
        "  shop: {kind: postgres, url: 'postgres://db/shop', policy: {deny: [hr.*]}}\n",
    )
    write(
        project / ".fons" / "sources.yaml",
        "version: 1\nsources:\n  shop: {kind: postgres, url: 'postgres://other/shop'}\n",
    )
    assert load_sources(project)["shop"].policy == ("deny",)
    with pytest.raises(FatalError, match="policy"):
        get_source("shop", cwd=project)
