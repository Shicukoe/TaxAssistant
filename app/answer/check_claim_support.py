"""Guardrail g: mỗi câu trong kết luận phải được căn cứ ủng hộ (docs/danh-gia.md, mục 6).

Làm theo cách của AlignScore (Zha và cộng sự, ACL 2023): ngữ cảnh cắt thành đoạn ~350 token, câu khẳng định cắt
thành từng câu; mỗi câu lấy điểm cao nhất trên các đoạn, điểm cả câu trả lời là trung bình. AlignScore chỉ có bản
tiếng Anh → hàm chấm là model NLI đa ngôn ngữ (config.NLI_MODEL), xác suất nhãn "entailment".

Ngữ cảnh = chữ của KHOẢN chứa mỗi trích dẫn đã qua kiểm (guardrail a), không chỉ câu trích — khoản 4 "áp dụng cho
ai" nằm ở câu dẫn của khoản. Bắt lỗi "suy luận sai": trích đúng nguyên văn nhưng áp cho đối tượng khác.
Câu dưới ngưỡng chỉ bị gắn cờ, không xoá câu trả lời. Chạy CPU: không tranh VRAM với llama-server.

Chạy bằng ONNX Runtime + tokenizers — không cần torch, transformers. Model chuyển một lần bằng optimum trong môi
trường riêng (scripts/convert_nli_to_onnx.sh). Dùng bản float32: điểm trùng bản PyTorch; bản int8 làm lệch điểm
đủ để đổi kết quả đạt / không đạt (docs/danh-gia.md, guardrail g).

Giới hạn chạy: câu trả lời nhiều ý (~20 câu × khoản dài) cần hàng trăm lượt NLI → mỗi câu chỉ chấm với
MAX_CHUNKS_PER_CLAIM đoạn có nhiều từ chung nhất (lệch khỏi AlignScore, vốn chấm mọi đoạn) và dừng sau
TIME_BUDGET_SECONDS; câu chưa kịp chấm không tính vào điểm. Guardrail này không bao giờ làm hỏng câu trả lời.

Chạy bài tự kiểm (không cần model): python -m app.answer.check_claim_support
"""

import asyncio
import json
import re
import time
from functools import lru_cache
from pathlib import Path

import numpy as np

import psycopg

from app import config
from app.answer.load_articles import load_chunk_texts
from app.answer.present_answer import SHOWN_STATES

CHUNK_TOKENS = 350  # theo AlignScore
MAX_TOKENS = 512  # giới hạn của mDeBERTa
MAX_CHUNKS_PER_CLAIM = 3
TIME_BUDGET_SECONDS = 60  # node có timeout 120 giây (answer_graph)
WORD = re.compile(r"\w+")
SENTENCE_END = re.compile(r"(?<=[.!?;:])\s+(?=[A-ZĐÀ-Ỹ0-9\"“(-])")


@lru_cache(maxsize=1)
def load_nli_model():
    """Nạp một lần cho cả tiến trình (~1 GB, vài giây trên CPU). Import muộn để app khởi động nhanh."""
    import onnxruntime
    from tokenizers import Tokenizer

    folder = Path(config.NLI_ONNX_DIR)
    tokenizer = Tokenizer.from_file(str(folder / "tokenizer.json"))
    # Cắt phần đoạn ngữ cảnh, giữ nguyên câu cần chấm — như truncation="only_first" của transformers
    tokenizer.enable_truncation(max_length=MAX_TOKENS, strategy="only_first")
    session = onnxruntime.InferenceSession(str(folder / "model.onnx"), providers=["CPUExecutionProvider"])
    # Lấy chỉ số nhãn từ config của model, không đoán thứ tự.
    id2label = json.loads((folder / "config.json").read_text(encoding="utf-8"))["id2label"]
    labels = {name.lower(): int(index) for index, name in id2label.items()}
    return tokenizer, session, labels["entailment"], labels["contradiction"]


def entailment_probabilities(tokenizer, session, pairs: list[tuple[str, str]]) -> np.ndarray:
    """Softmax trên ba nhãn cho từng cặp (đoạn, câu), chạy một mẻ — đệm bằng id của token [PAD]."""
    encodings = tokenizer.encode_batch(pairs)
    width = max(len(e.ids) for e in encodings)
    pad = tokenizer.token_to_id("[PAD]")
    input_ids = np.array([e.ids + [pad] * (width - len(e.ids)) for e in encodings], dtype=np.int64)
    attention = np.array([e.attention_mask + [0] * (width - len(e.ids)) for e in encodings], dtype=np.int64)
    logits = session.run(None, {"input_ids": input_ids, "attention_mask": attention})[0]
    exp = np.exp(logits - logits.max(axis=1, keepdims=True))
    return exp / exp.sum(axis=1, keepdims=True)


def split_sentences(text: str) -> list[str]:
    """Tách câu tiếng Việt đơn giản. Không tách ở dấu phẩy: '1,5 lít' là một con số."""
    return [s.strip() for s in SENTENCE_END.split(text) if len(s.strip()) >= 15]


def split_into_chunks(text: str, tokenizer) -> list[str]:
    """Gộp câu thành đoạn tối đa ~350 token."""
    chunks, current, current_tokens = [], [], 0
    for sentence in split_sentences(text) or [text]:
        tokens = len(tokenizer.encode(sentence, add_special_tokens=False).ids)
        if current and current_tokens + tokens > CHUNK_TOKENS:
            chunks.append(" ".join(current))
            current, current_tokens = [], 0
        current.append(sentence)
        current_tokens += tokens
    if current:
        chunks.append(" ".join(current))
    return chunks


def closest_chunks(claim: str, chunks: list[str]) -> list[str]:
    """MAX_CHUNKS_PER_CLAIM đoạn có nhiều từ chung với câu nhất — giữ thứ tự gốc."""
    words = set(WORD.findall(claim.lower()))
    ranked = sorted(range(len(chunks)), key=lambda i: -len(words & set(WORD.findall(chunks[i].lower()))))
    return [chunks[i] for i in sorted(ranked[:MAX_CHUNKS_PER_CLAIM])]


def score_claims(claims: list[str], context: str) -> list[dict]:
    """Mỗi câu: điểm ủng hộ = max P(entailment) trên các đoạn gần nhất; kèm P(contradiction) của đoạn đó.
    Hết TIME_BUDGET_SECONDS thì dừng — chỉ trả các câu đã chấm."""
    tokenizer, session, entail_index, contradict_index = load_nli_model()
    all_chunks = split_into_chunks(context, tokenizer)
    results, started = [], time.monotonic()
    for claim in claims:
        if time.monotonic() - started > TIME_BUDGET_SECONDS:
            break
        chunks = closest_chunks(claim, all_chunks)
        probabilities = entailment_probabilities(tokenizer, session, [(chunk, claim) for chunk in chunks])
        best = int(np.argmax(probabilities[:, entail_index]))
        results.append({
            "cau": claim,
            "diem_ung_ho": round(float(probabilities[best, entail_index]), 3),
            "diem_mau_thuan": round(float(probabilities[best, contradict_index]), 3),
        })
    return results


async def load_clause_context(citations: list[dict]) -> str:
    """Chữ của khoản (không có khoản thì Điều) chứa mỗi trích dẫn đã qua kiểm, bỏ trùng."""
    verified = [c for c in citations if c.get("trang_thai") == "dat"]
    texts = await load_chunk_texts(list({c["chunk_id"] for c in verified}))
    pieces = []
    async with await psycopg.AsyncConnection.connect(config.DATABASE_CONNECTION) as conn:
        for citation in verified:
            cursor = await conn.execute(
                "select char_start, char_end from chunk_positions "
                "where chunk_id = %s and level in ('khoan', 'dieu', 'muc', 'doan') and char_start <= %s and %s < char_end "
                "order by (level = 'khoan') desc, char_end - char_start limit 1",
                (citation["chunk_id"], citation["vi_tri_ky_tu"], citation["vi_tri_ky_tu"]),
            )
            span = await cursor.fetchone()
            text = texts[citation["chunk_id"]]
            piece = text[span[0]:span[1]] if span else citation["trich_dan"]
            if piece not in pieces:
                pieces.append(piece)
    return "\n".join(pieces)


async def check_claim_support(state: dict) -> dict:
    """Node LangGraph. Không có căn cứ đã qua kiểm thì không có gì để chấm."""
    if not state.get("has_cause"):
        return {"claim_support": [], "support_score": None}
    sentences = split_sentences(state["draft"].get("ket_luan", ""))
    shown = [c for c in state["citations"] if c["trang_thai"] in SHOWN_STATES]
    # Câu có dấu [n] chấm với đúng khoản của căn cứ n (present_answer đánh số theo thứ tự hiện); không có dấu → mọi khoản
    groups: dict[tuple[int, ...], list[str]] = {}
    for sentence in sentences:
        marks = tuple(sorted({int(n) for n in re.findall(r"\[(\d+)\]", sentence) if 1 <= int(n) <= len(shown)}))
        groups.setdefault(marks, []).append(re.sub(r"\s*\[\d+\]", "", sentence))
    claims, results = [c for group in groups.values() for c in group], []
    for marks, group in groups.items():
        context = await load_clause_context([shown[n - 1] for n in marks] if marks else state["citations"])
        if context:
            results += await asyncio.to_thread(score_claims, group, context)  # model đồng bộ → chạy ở thread riêng
    if not claims:
        return {"claim_support": [], "support_score": None}
    if not results:
        return {"claim_support": [], "support_score": None, "claim_unscored": len(claims)}
    for result in results:
        result["dat"] = result["diem_ung_ho"] >= config.NLI_SUPPORT_THRESHOLD
    support_score = round(sum(r["diem_ung_ho"] for r in results) / len(results), 3)
    warnings = [f"⚠ Câu chưa được căn cứ ủng hộ (điểm {r['diem_ung_ho']}): \"{r['cau']}\"" for r in results
                if not r["dat"]]
    # Chế độ đo: chưa hiện cảnh báo cho tới khi ngưỡng được hiệu chỉnh trên tập kiểm định (config.NLI_WARNINGS_VISIBLE).
    visible = warnings if config.NLI_WARNINGS_VISIBLE else []
    answer_text = state["answer_text"] + ("\n" + "\n".join(visible) if visible else "")
    # guardrail g ghi cùng dạng với check_answer (tầng 2: ngữ nghĩa) — chế độ đo: chưa chặn câu trả lời
    checks = (state.get("guardrail_checks") or []) + [{
        "tang": 2, "ten": "g_cau_duoc_ung_ho", "dat": all(r["dat"] for r in results),
        "hanh_dong": "" if all(r["dat"] for r in results) else ("canh_bao" if config.NLI_WARNINGS_VISIBLE else "chi_do"),
        "chi_tiet": [{"cau": r["cau"][:120], "diem": r["diem_ung_ho"]} for r in results if not r["dat"]]}]
    return {"claim_support": results, "support_score": support_score, "answer_text": answer_text,
            "claim_unscored": len(claims) - len(results), "guardrail_checks": checks}


def self_check() -> None:
    chunks = ["Phạt 20% số tiền thuế khai thiếu.", "Hóa đơn điện tử là hóa đơn có mã.", "Thời hạn nộp hồ sơ khai thuế quý.",
              "Chứng từ thanh toán không dùng tiền mặt từ 05 triệu đồng.", "Khai bổ sung hồ sơ khai thuế."]
    picked = closest_chunks("Khoản chi từ 05 triệu đồng phải có chứng từ thanh toán không dùng tiền mặt", chunks)
    assert len(picked) == MAX_CHUNKS_PER_CLAIM and chunks[3] in picked, picked
    assert closest_chunks("x", chunks[:2]) == chunks[:2], "ít đoạn hơn giới hạn → lấy hết"
    print("PASS")


if __name__ == "__main__":
    self_check()
