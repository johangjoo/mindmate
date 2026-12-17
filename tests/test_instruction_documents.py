"""Synthetic PDFs only. Integration tables are isolated inside one PostgreSQL session."""
import asyncio
import base64
from contextlib import contextmanager
import json
import os
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase, skipUnless
from unittest.mock import patch, AsyncMock, Mock

from fastapi import FastAPI, Header, HTTPException
from fastapi.testclient import TestClient
import pymupdf

from server import instruction_documents as docs
from server.instruction_api import active_documents, create_router
from server.instruction_writer import _Draft, generate_instructions
from src.document_search import dispatch, tools_for_scope, with_document_rules


def sample_pdf(pages, **save_options):
    with pymupdf.open() as pdf:
        for text in pages:
            pdf.new_page().insert_text((32,60), text, fontname='korea')
        return {"name": "면접.pdf", "data": base64.b64encode(pdf.tobytes(**save_options)).decode()}


def dense_pdf(count, extra=0):
    # 29 lines of 99 characters and a newline, then 100 more characters.
    with pymupdf.open() as pdf:
        for i in range(count):
            text = ("A"*99 + "\n")*29 + "B"*(100 + (extra if i == 0 else 0))
            pdf.new_page().insert_text((20,30), text, fontname="cour", fontsize=8)
        return {"name": "dense.pdf", "data": base64.b64encode(pdf.tobytes(deflate=True)).decode()}


class DocumentTests(TestCase):
    def test_text_and_bounds(self):
        pdf = sample_pdf(["실무 면접 안내 자료입니다.", "문제 해결 발표 83초"])
        result = docs._extract([pdf])
        self.assertIn("83", result[0][1][1])
        self.assertEqual(len(result[0][1]), 2)
        pieces = list(docs.split_page("A"*950+"\n"+"B"*1300))
        self.assertTrue(all(len(p) <= 1000 for p in pieces))
        self.assertIn("A"*20+"\n"+"B"*20,pieces[1])
        self.assertTrue(pieces[-1].endswith("B"*70))

    def assert_pdf_error(self, files, status, detail):
        with self.assertRaises(HTTPException) as raised:
            docs._extract(files)
        self.assertEqual((raised.exception.status_code, raised.exception.detail), (status, detail))
        self.assertEqual(raised.exception.headers["X-MindMate-PDF-Error"], detail)

    def test_single_and_combined_page_limit(self):
        def pages(count):
            return dict(sample_pdf(["모의 면접 자료 0123456789"]*count), name=f"{count}.pdf")

        self.assertEqual(len(docs._extract([pages(60)])[0][1]), 60)
        self.assertEqual([len(t) for _, t in docs._extract([pages(39), pages(21)])], [39, 21])
        self.assert_pdf_error([pages(61)], 413, "PDF_PAGE_LIMIT")
        self.assert_pdf_error([pages(39), pages(22)], 413, "PDF_PAGE_LIMIT")

    def test_text_limit_is_separate_from_page_limit(self):
        _, texts = docs._extract([dense_pdf(60)])[0]
        self.assertEqual(sum(map(len, texts)), 180000)
        self.assert_pdf_error([dense_pdf(60, extra=1)], 413, "PDF_TEXT_LIMIT")
        self.assert_pdf_error([dense_pdf(30), dict(dense_pdf(30, extra=1), name="second.pdf")],
                              413, "PDF_TEXT_LIMIT")

    def test_password_image_and_damage_have_distinct_errors(self):
        protected = sample_pdf(["Interview questions"], encryption=pymupdf.PDF_ENCRYPT_AES_256,
                               user_pw="fixture", owner_pw="fixture-owner")
        with pymupdf.open() as pdf:
            image = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0,0,4,4), 0)
            image.clear_with(127)
            pdf.new_page().insert_image(pymupdf.Rect(20,20,80,80), pixmap=image)
            scan = {"name": "scan.pdf", "data": base64.b64encode(pdf.tobytes()).decode()}
        self.assert_pdf_error([protected], 422, "PDF_PASSWORD")
        self.assert_pdf_error([scan], 422, "PDF_NO_TEXT")
        self.assert_pdf_error([sample_pdf([""])], 422, "PDF_NO_TEXT")
        self.assert_pdf_error([{"name":"broken.pdf", "data":"JVBERi0="}], 422, "PDF_UNREADABLE")

    def test_generate_returns_only_error_codes_for_the_mobile_bridge(self):
        app = FastAPI()
        database = Mock(side_effect=AssertionError("Preview must not access the database"))
        app.include_router(create_router(database, lambda: None, generate_instructions))
        with (TestClient(app) as client, patch.dict(os.environ, {"OPENAI_API_KEY":"fixture"}),
              patch("server.instruction_writer.AsyncOpenAI") as provider):
            for pdf, status, code in [(sample_pdf(["page 0123456789"]*61), 413, "PDF_PAGE_LIMIT"),
                                      (sample_pdf([""]), 422, "PDF_NO_TEXT")]:
                body = dict(robot_name="도담", user_name="민서", purpose="면접관", additional="",
                            documents=[pdf], use_memory=False)
                result = client.post("/users/test/instructions/generate", json=body)
                self.assertEqual(result.status_code, status)
                self.assertEqual(result.headers["X-MindMate-PDF-Error"], code)
                self.assertEqual(result.headers["Cache-Control"], "private, no-store")
                self.assertEqual(result.json(), {"detail":code})
            provider.assert_not_called()
            database.assert_not_called()

    def test_personal_tools_disabled_without_disabling_normal_sessions(self):
        tools = [{"name":n} for n in ["recall_memory", "get_user_profile", "list_tasks", "list_diaries", "end_session"]]
        self.assertEqual(tools_for_scope(tools, None), tuple(tools))
        self.assertEqual(with_document_rules("base", None), "base")
        scope = dict(use_memory=False, preset_id="selected", documents=[])
        self.assertEqual([t["name"] for t in tools_for_scope(tools,scope)], ["end_session","search_documents"])
        execute = Mock()
        for name in ("get_user_profile","list_diaries","list_tasks","recall_memory","other"):
            self.assertFalse(asyncio.run(dispatch(scope,None,name,{},execute))["ok"])
        execute.assert_not_called()
        client=Mock()
        self.assertFalse(asyncio.run(dispatch(scope,client,"search_documents",
            {"preset_id":"other","query":"topic"},execute))["ok"])
        client._post_json.assert_not_called()
        self.assertEqual(len(tools_for_scope(tools,dict(scope,use_memory=True))), 6)


@skipUnless(os.getenv("MINDMATE_TEST_DATABASE_URL"), "PostgreSQL TEMP tables only")
class DocumentFlow(TestCase):
    def setUp(self):
        import psycopg
        from pgvector.psycopg import register_vector
        from psycopg.rows import dict_row
        from server import main as api
        db = psycopg.connect(os.environ["MINDMATE_TEST_DATABASE_URL"], row_factory=dict_row, autocommit=True)
        self.addCleanup(db.close)
        self.db = db
        register_vector(db)
        db.execute("SET search_path TO pg_temp,pg_catalog,public")
        db.execute("CREATE TEMP TABLE users(user_id text primary key,user_name text,robot_name text,persona text)")
        db.execute("INSERT INTO pg_temp.users VALUES ('test','민서','하루','일반 대화'),('other','민서','하루','일반 대화')")
        migrations = Path(__file__).resolve().parents[1]/"server"/"migrations"
        for script in ("012_instruction_presets.sql","013_instruction_documents.sql"):
            sql = (migrations/script).read_text(encoding="utf-8")
            db.execute(sql.replace("CREATE TABLE IF NOT EXISTS","CREATE TEMP TABLE IF NOT EXISTS"))
        for table in ("users","instruction_presets","instruction_documents","instruction_document_chunks"):
            self.assertTrue(db.execute("SELECT relnamespace=pg_my_temp_schema() AS ok FROM pg_class WHERE oid=%s::regclass",
                                       (table,)).fetchone()["ok"])
        # Apply the upgrade only after confirming the target is a session-local table.
        db.execute((migrations/"014_instruction_pdf_pages.sql").read_text(encoding="utf-8"))

        @contextmanager
        def conn():
            with db.transaction():
                yield db
        def auth(user_id: str, x_api_key: str = Header(default="")):
            if x_api_key != user_id + "-fixture":
                raise HTTPException(401)
        self.api=api
        self.enterContext(patch.object(api,'get_conn',conn))
        self.pack_builder=self.enterContext(patch.object(api,'get_or_build_character_memory_pack',return_value={
            "user":{"user_id":"test"},"text":"PRIVATE MEMORY"}))
        self.enterContext(patch.object(api,"build_task_context",return_value="PRIVATE TASKS"))
        self.enterContext(patch.object(api.memory_pending,"attach_pending",side_effect=lambda c,p,*a:p))
        self.enterContext(patch.object(api,"require_user_profile",return_value={}))
        self.writer = AsyncMock(return_value="면접 질문을 하나씩 한다.")
        self.embed = self.enterContext(patch.object(docs,"vectors",side_effect=self.fake_vectors))
        app=FastAPI()
        app.include_router(create_router(conn,auth,self.writer,docs.index_documents))
        app.include_router(docs.create_search_router(conn,auth,active_documents))
        self.client=TestClient(app,headers={"X-API-Key":"test-fixture"})
        self.addCleanup(self.client.close)
        self.url="/users/test/instructions"
        self.fields=dict(robot_name="도담",user_name="민서",purpose="면접관",additional="한 번에 하나씩",
                         documents=[sample_pdf(["지원동기와 경험을 확인한다.", "실무발표는 83초로 제한한다."])],
                         use_memory=False)

    @staticmethod
    async def fake_vectors(texts):
        return [[1.,0.] + [0.]*1534 if "발표" in t else [0.,1.] + [0.]*1534 for t in texts]

    def save(self, value):
        result = self.client.post(self.url,json=value)
        self.assertEqual(result.status_code,200)
        self.assertNotIn('data',result.json()['documents'][0])
        return result.json()

    def apply(self,pid):
        before = self.client.get(self.url).json()["profile"]
        response=self.client.post(self.url+"/"+pid+"/apply",json={"expected_version":before["version"]})
        self.assertEqual(response.status_code,200)
        return response.json()

    def pack(self):
        return self.api.get_character_memory_pack("test", "shared",0,0,0,12000,False,False)

    def test_long_interview_pdf_from_generation_to_last_page_search(self):
        pdf = sample_pdf(["지원동기와 경험을 확인한다."]*38 + ["최종 발표 시간은 97초입니다."])
        fields = dict(self.fields, documents=[pdf])
        self.writer.side_effect = generate_instructions
        with patch.dict(os.environ, {"OPENAI_API_KEY":"fixture"}), patch("server.instruction_writer.AsyncOpenAI") as client:
            parse = AsyncMock(return_value=SimpleNamespace(status="completed",
                              output_parsed=_Draft(persona="면접 질문을 하나씩 한다.")))
            client.return_value.__aenter__.return_value.responses.parse = parse
            draft = self.client.post(self.url+"/generate", json=fields)
        self.assertEqual(draft.status_code, 200, draft.text)
        overview = json.loads(parse.call_args.kwargs["input"])["documents"][0]
        self.assertEqual(overview["pages"][-1]["page"], 39)
        self.assertIn("97", overview["pages"][-1]["extract"])
        item = self.save(dict(fields, title="모의 면접", **draft.json()))
        expected = [{"name":pdf["name"], "pages":39}]
        self.assertEqual(item["documents"], expected)
        self.assertEqual(self.client.get(self.url).json()["items"], [item])
        self.assertIn(item, self.apply(item["id"])["items"])
        self.assertEqual(self.pack()["user"]["document_search"]["documents"], expected)
        response = self.client.post(self.url+"/search", json={"preset_id":item["id"], "query":"39쪽 발표 시간"})
        self.assertEqual(response.status_code, 200, response.text)
        first = response.json()["results"][0]
        self.assertEqual((first["name"], first["page"]), (pdf["name"], 39))
        self.assertIn("97", first["excerpt"])

    def test_numbered_question_exact_search_cannot_cross_presets_or_return_answers(self):
        pdf = sample_pdf(["11 번 질문\n趣味は何ですか。\n11 번 답변\n기타 연주입니다.",
                          "1 번 질문\n自己紹介をお願いします。\n1 번 답변\n비공개 예시입니다."])
        item = self.save(dict(self.fields,documents=[pdf],title="질문",persona="번호를 골라 연습한다."))
        body = {"preset_id":item["id"],"query":"一番"}
        self.assertEqual(self.client.post(self.url+"/search",json=body).status_code,409)
        self.apply(item["id"])
        self.embed.reset_mock()
        for query in ("일번","1번","一番","イチバン","1番の質問","１"):
            result = self.client.post(self.url+"/search",json=dict(body,query=query)).json()
            self.assertEqual(result["question_number"],1)
            hit, = result["results"]
            self.assertEqual(hit["page"],2)
            self.assertIn("自己紹介",hit["excerpt"])
            self.assertNotIn("비공개",hit["excerpt"])
        self.assertEqual(self.client.post(self.url+"/search", json=dict(body,query="3번")).json()["results"],[])
        self.assertEqual(self.client.post("/users/other/instructions/search",json=body).status_code,401)
        self.embed.assert_not_awaited()
        another = self.save(dict(self.fields, title="별도 자료",persona="두 번째 지시사항"))
        self.embed.reset_mock()  # Saving the second PDF builds its own index.
        self.apply(another["id"])
        self.assertEqual(self.client.post(self.url+"/search",json=body).status_code,409)
        self.embed.assert_not_awaited()

    def test_select_switch_private_data_and_stale_scope(self):
        draft=self.client.post(self.url+"/generate",json=self.fields)
        self.assertEqual(draft.status_code,200)
        item=self.save(dict(self.fields,title="면접",**draft.json()))
        self.assertEqual(self.embed.await_count,1)
        self.assertNotIn("document_search", self.pack()["user"])
        query=dict(preset_id=item["id"],query="발표 몇 초")
        self.assertEqual(self.client.post(self.url+"/search",json=query).status_code,409)
        self.assertEqual(self.embed.await_count,1)
        selected=self.apply(item["id"])
        pack=self.pack()
        self.assertNotIn("PRIVATE",str(pack))
        self.assertFalse(pack["user"]["document_search"]["use_memory"])
        with self.assertRaises(HTTPException) as blocked:
            self.api.recall_detail("test",None)
        self.assertEqual(blocked.exception.status_code,403)
        hits=self.client.post(self.url+"/search",json=query).json()["results"]
        self.assertEqual(hits[0]["page"],2)
        self.assertIn("83",hits[0]["excerpt"])
        self.assertEqual(self.client.post("/users/other/instructions/search",json=query).status_code,401)
        self.assertEqual(self.client.post("/users/other/instructions/search",json=query,
                         headers={"X-API-Key":"other-fixture"}).status_code,409)
        combined=self.save(dict(self.fields,title="기억 포함",persona="기억도 함께 확인한다.",use_memory=True))
        self.apply(combined['id'])
        pack=self.pack()
        self.assertIn("PRIVATE MEMORY",pack["text"])
        self.assertTrue(pack["user"]["document_search"]["use_memory"])
        self.assertEqual(self.client.post(self.url+"/search",json=query).status_code,409)
        self.client.delete(self.url+"/"+item["id"]).raise_for_status()
        original=next(x for x in selected["items"] if x["id"]!=item["id"])
        self.apply(original["id"])
        self.assertNotIn("document_search",self.pack()["user"])
        self.client.delete(self.url+"/"+combined["id"]).raise_for_status()
        self.assertEqual(self.db.execute('SELECT count(*) AS n FROM pg_temp.instruction_document_chunks').fetchone()["n"],0)
