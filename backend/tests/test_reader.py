"""Reader: selections, questions, follow-ups, branches, and what the model is given."""

import base64
import json
import uuid

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from readit.config import Settings
from readit.db.models import Anchor, Paper, Profile, QANode
from readit.events import NullPublisher
from readit.llm.router import LLMRouter
from readit.llm.types import CallContext, Task
from readit.services.ingest import storage
from readit.services.ingest.pipeline import Ingest
from readit.services.reader import ask
from tests.pdfs import make_pdf

# 1x1 transparent PNG
PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg=="
)
PNG_URL = "data:image/png;base64," + base64.b64encode(PNG).decode()


@pytest.fixture
async def paper(
    session: AsyncSession, settings: Settings, profile: Profile, router: LLMRouter
) -> Paper:
    digest, path = storage.store_pdf(make_pdf(), profile.id, settings)
    p = Paper(profile_id=profile.id, title="A Tiny Study", source="upload", sha256=digest,
              pdf_path=str(path), status="queued")  # fmt: skip
    session.add(p)
    await session.commit()
    cfg = settings.model_copy(update={"grobid_enabled": False})
    await Ingest(session, cfg, router, NullPublisher()).run(p.id)
    return p


def parse_sse(text: str) -> list[tuple[str, dict]]:
    events = []
    for block in text.strip().split("\n\n"):
        lines = dict(line.split(": ", 1) for line in block.split("\n") if ": " in line)
        events.append((lines["event"], json.loads(lines["data"])))
    return events


async def _anchor(client: httpx.AsyncClient, paper: Paper, **body: object) -> dict:
    payload = {"kind": "text", "page": 1, "rects": [[0.1, 0.2, 0.5, 0.02]],
               "quote": "We study attention mechanisms."} | body  # fmt: skip
    resp = await client.post(f"/api/papers/{paper.id}/anchors", json=payload)
    assert resp.status_code == 200, resp.text
    return resp.json()


async def _ask(client: httpx.AsyncClient, paper: Paper, **body: object) -> list[tuple[str, dict]]:
    resp = await client.post(f"/api/papers/{paper.id}/ask", json=body)
    assert resp.status_code == 200, resp.text
    return parse_sse(resp.text)


async def test_anchor_validation(client: httpx.AsyncClient, paper: Paper) -> None:
    base = f"/api/papers/{paper.id}/anchors"
    rect = [[0.1, 0.1, 0.2, 0.2]]
    no_text = await client.post(base, json={"kind": "text", "page": 1, "rects": rect, "quote": " "})
    assert no_text.status_code == 422
    bad_page = await client.post(
        base, json={"kind": "text", "page": 99, "rects": rect, "quote": "x"}
    )
    assert bad_page.status_code == 422
    bad_img = await client.post(
        base, json={"kind": "area", "page": 1, "rects": rect, "image": "data:image/gif;base64,AAAA"}
    )
    assert bad_img.status_code == 422 and "PNG or JPEG" in bad_img.json()["detail"]


async def test_area_anchor_stores_image(client: httpx.AsyncClient, paper: Paper) -> None:
    anchor = await _anchor(client, paper, kind="area", quote=None, image=PNG_URL)
    assert anchor["has_image"]
    img = await client.get(f"/api/anchors/{anchor['id']}/image")
    assert img.status_code == 200 and img.content == PNG


async def test_root_question_streams_and_saves(client: httpx.AsyncClient, paper: Paper) -> None:
    anchor = await _anchor(client, paper)
    events = await _ask(client, paper, question="What is attention?", anchor_id=anchor["id"])
    kinds = [e for e, _ in events]
    assert kinds[0] == "node" and kinds[-1] == "done" and "delta" in kinds
    done = events[-1][1]
    assert done["status"] == "done" and done["relation"] == "root" and done["parent_id"] is None
    assert done["answer"].startswith("echo:") and "What is attention?" in done["answer"]
    assert (done["provider"], done["model"]) == ("fake", "echo")


async def test_followups_and_branches_form_a_tree(client: httpx.AsyncClient, paper: Paper) -> None:
    anchor = await _anchor(client, paper)
    root = (await _ask(client, paper, question="Q1", anchor_id=anchor["id"]))[-1][1]
    follow = (await _ask(client, paper, question="Q2", parent_id=root["id"], relation="followup"))[
        -1
    ][1]
    branch = (await _ask(client, paper, question="Q3", parent_id=root["id"], relation="branch"))[
        -1
    ][1]
    deeper = (
        await _ask(client, paper, question="Q4", parent_id=branch["id"], relation="followup")
    )[-1][1]

    assert follow["anchor_id"] == anchor["id"] == branch["anchor_id"]
    assert (follow["parent_id"], follow["relation"]) == (root["id"], "followup")
    assert (branch["parent_id"], branch["relation"]) == (root["id"], "branch")
    assert deeper["parent_id"] == branch["id"]

    listed = (await client.get("/api/papers")).json()
    assert listed[0]["question_count"] == 4
    assert (await client.get(f"/api/papers/{paper.id}")).json()["question_count"] == 4

    threads = (await client.get(f"/api/papers/{paper.id}/threads")).json()
    assert [a["id"] for a in threads["anchors"]] == [anchor["id"]]
    assert [n["question"] for n in threads["nodes"]] == ["Q1", "Q2", "Q3", "Q4"]

    # Deleting the branch removes what was asked inside it, nothing else.
    assert (await client.delete(f"/api/qa/{branch['id']}")).status_code == 204
    left = [
        n["question"] for n in (await client.get(f"/api/papers/{paper.id}/threads")).json()["nodes"]
    ]
    assert left == ["Q1", "Q2"]

    # Deleting the selection removes its whole tree.
    assert (await client.delete(f"/api/anchors/{anchor['id']}")).status_code == 204
    assert (await client.get(f"/api/papers/{paper.id}/threads")).json() == {
        "anchors": [],
        "nodes": [],
    }


async def test_bad_asks_rejected(client: httpx.AsyncClient, paper: Paper, session: AsyncSession,
                                 profile: Profile) -> None:  # fmt: skip
    url = f"/api/papers/{paper.id}/ask"
    assert (await client.post(url, json={"question": "x"})).status_code == 422
    assert (
        await client.post(url, json={"question": "x", "relation": "followup"})
    ).status_code == 422
    missing = {"question": "x", "parent_id": str(uuid.uuid4()), "relation": "branch"}
    assert (await client.post(url, json=missing)).status_code == 404

    other = Paper(profile_id=profile.id, title="Other", status="ready")
    session.add(other)
    await session.commit()
    anchor = await _anchor(client, paper)
    wrong = {"question": "x", "anchor_id": anchor["id"]}
    assert (await client.post(f"/api/papers/{other.id}/ask", json=wrong)).status_code == 422


async def test_context_for_branch_includes_path_selection_and_excerpts(
    session: AsyncSession, router: LLMRouter, paper: Paper, profile: Profile
) -> None:
    anchor = Anchor(profile_id=profile.id, paper_id=paper.id, kind="text", page=1,
                    rects=[[0, 0, 1, 1]], quote="We study attention mechanisms.")  # fmt: skip
    session.add(anchor)
    await session.flush()
    root = QANode(
        profile_id=profile.id,
        paper_id=paper.id,
        anchor_id=anchor.id,
        relation="root",
        question="What is attention?",
        answer="It weighs words.",
        status="done",
        pages=[],
    )
    session.add(root)
    await session.flush()
    ctx = CallContext(profile_id=profile.id, paper_id=paper.id)
    built = await ask.build_context(session, router, profile, paper, anchor, root,
                                    "What does weigh mean?", "branch", ctx)  # fmt: skip

    assert built.task is Task.EXPLAIN
    roles = [m.role for m in built.messages]
    assert roles == ["system", "user", "assistant", "user"]
    assert "plain everyday words" in built.messages[0].content  # reading level "new"
    first = built.messages[1].content
    assert "A Tiny Study" in first and "<excerpt p. 1>" in first
    assert '"""\nWe study attention mechanisms.\n"""' in first
    assert first.endswith("Question: What is attention?")
    assert built.messages[2].content == "It weighs words."
    assert built.messages[3].content.startswith("About your previous answer")
    assert built.messages[3].content.endswith("What does weigh mean?")
    assert built.excerpt_pages and set(built.excerpt_pages) <= {1, 2}


async def test_area_question_uses_vision_model_with_image(
    client: httpx.AsyncClient, paper: Paper, session: AsyncSession, router: LLMRouter,
    profile: Profile,
) -> None:  # fmt: skip
    anchor_json = await _anchor(client, paper, kind="area", quote=None, image=PNG_URL)
    anchor = await session.get(Anchor, uuid.UUID(anchor_json["id"]))
    assert anchor is not None
    ctx = CallContext(profile_id=profile.id, paper_id=paper.id)
    built = await ask.build_context(session, router, profile, paper, anchor, None,
                                    "What does this figure show?", "root", ctx)  # fmt: skip
    assert built.task is Task.VISION
    assert built.messages[1].images and built.messages[1].images[0].startswith("data:image/png")
    events = await _ask(client, paper, question="What does this figure show?",
                        anchor_id=anchor_json["id"])  # fmt: skip
    assert "[images: 1]" in events[-1][1]["answer"]


async def test_model_error_is_saved_and_can_be_regenerated(
    client: httpx.AsyncClient, paper: Paper, settings: Settings, session: AsyncSession
) -> None:
    anchor = await _anchor(client, paper)
    settings.default_model_explain = "fake/fail"
    events = await _ask(client, paper, question="Q", anchor_id=anchor["id"])
    assert ("error" in [e for e, _ in events]) and events[-1][1]["status"] == "error"
    node_id = events[-1][1]["id"]
    saved = (
        await session.execute(select(QANode).where(QANode.id == uuid.UUID(node_id)))
    ).scalar_one()
    assert saved.status == "error" and saved.error

    settings.default_model_explain = "fake/echo"
    regen = parse_sse((await client.post(f"/api/qa/{node_id}/regenerate")).text)
    assert regen[-1][1]["status"] == "done" and regen[-1][1]["id"] == node_id


@pytest.mark.parametrize(
    ("answer", "pages"),
    [("See (p. 4) and (p.2).", [2, 4]), ("Pages (pp. 3-5) say so.", [3, 4, 5]),
     ("Nothing cited.", []), ("Bad (p. 99).", [])],
)  # fmt: skip
def test_cited_pages(answer: str, pages: list[int]) -> None:
    assert ask.cited_pages(answer, page_count=10) == pages
