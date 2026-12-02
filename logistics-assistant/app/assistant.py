"""Логика «Умного ассистента» (п. 6 ТЗ).

Цепочка: вопрос клиента -> данные его заказа из базы -> поиск похожих скриптов
контакт-центра -> запрос в GigaChat -> ответ в том же окне чата.
Нет уверенного ответа или клиент просит оператора -> диалог передаётся
в контакт-центр вместе со всей историей.
"""
import json
import re
from dataclasses import dataclass, field

from app.config import settings
from app.db import main_db
from app.gigachat import GigaChatError, gigachat
from app.logging_setup import log

SYSTEM_PROMPT = (
    "Ты — «Умный ассистент» транспортной компании «ТрансЛогик». Ты общаешься с клиентом "
    "в чате личного кабинета. Отвечай на русском языке, вежливо, кратко (до 120 слов), "
    "по делу. Опирайся ТОЛЬКО на данные заказа и скрипты операторов, приведённые ниже. "
    "Не придумывай суммы, даты, номера и обещания, которых нет в данных. "
    "Если данных недостаточно для уверенного ответа — так и скажи и предложи "
    "подключить оператора контакт-центра."
)

# Просьба живого человека — передаём оператору без обращения к модели
OPERATOR_KEYWORDS = ("оператор", "человек", "менеджер", "живой", "соедините", "позвать", "позвонить мне")

_STOPWORDS = {
    "и", "в", "во", "не", "на", "я", "мы", "вы", "он", "она", "они", "это", "этот", "эта",
    "мне", "меня", "мой", "моя", "наш", "наш", "как", "что", "где", "когда", "почему",
    "зачем", "можно", "нужно", "надо", "бы", "же", "ли", "за", "по", "из", "от", "до",
    "о", "об", "а", "но", "или", "у", "к", "с", "со", "для", "да", "нет", "есть",
    "пожалуйста", "подскажите", "скажите", "хочу", "хотел", "был", "была", "будет",
    "заказ", "заказа", "заказе",
}


def _tokenize(text: str) -> set[str]:
    words = re.findall(r"[а-яёa-z0-9-]{2,}", text.lower())
    return {w for w in words if w not in _STOPWORDS}


def _words_match(a: str, b: str) -> bool:
    """Черновая морфология: слова считаются одинаковыми при точном совпадении
    либо общем префиксе-основе от 6 букв («задерживается» ~ «задержку»)."""
    if a == b:
        return True
    if len(a) >= 6 and len(b) >= 6 and a[:6] == b[:6]:
        return True
    # краткие формы слов: совпадение первых 4 букв для слов 4–5 букв («счёт»/«счёта»)
    if 4 <= len(a) <= 5 and 4 <= len(b) <= 5 and a[:4] == b[:4]:
        return True
    return False


def load_scripts() -> list[dict]:
    with main_db() as conn:
        rows = conn.execute("SELECT title, topic, body FROM scripts ORDER BY code").fetchall()
    return [dict(r) for r in rows]


def score_scripts(question: str, scripts: list[dict]) -> list[tuple[dict, float]]:
    """Поиск похожих скриптов: совпадение ключевых слов (с учётом основ)."""
    q_tokens = _tokenize(question)
    if not q_tokens:
        return []
    scored = []
    for s in scripts:
        s_tokens = _tokenize(f"{s['title']} {s['topic']} {s['body']}")
        overlap = sum(
            1 for q in q_tokens
            if any(_words_match(q, t) for t in s_tokens)
        )
        if overlap == 0:
            continue
        norm = overlap / max(3, len(q_tokens))
        scored.append((s, round(min(norm, 1.0), 3)))
    scored.sort(key=lambda pair: pair[1], reverse=True)
    return scored


def _order_summary(order) -> str:
    if not order:
        return "Конкретный заказ не выбран."
    parts = [
        f"номер {order['number']}", f"маршрут {order['from_city']} — {order['to_city']}",
        f"статус «{order['status']}»", f"груз: {order['cargo']} ({order['weight_kg']} кг)",
        f"плановая дата доставки {order['planned_date']}",
    ]
    if order.get("status_comment"):
        parts.append(f"комментарий к статусу: {order['status_comment']}")
    return "; ".join(parts)


@dataclass
class AssistantReply:
    content: str
    confidence: float
    matched: list[dict] = field(default_factory=list)
    source: str = "gigachat"          # gigachat | stub | escalation
    escalated: bool = False


def _escalation_reply(reason: str) -> AssistantReply:
    return AssistantReply(
        content=(
            f"{reason} Передаю диалог оператору контакт-центра — он подключится "
            "к этому чату и увидит всю историю переписки. Обычно ответ приходит "
            "в течение нескольких минут в рабочее время (пн–пт, 8:00–20:00)."
        ),
        confidence=0.0,
        source="escalation",
        escalated=True,
    )


def _stub_answer(question: str, order, top: list[tuple[dict, float]]) -> str | None:
    """Демо-ответ без модели: выдержка из скрипта + данные заказа."""
    if not top:
        return None
    script = top[0][0]
    order_line = f"По вашему заказу: {_order_summary(order)}.\n\n" if order else ""
    return (
        f"Здравствуйте! {order_line}"
        f"Что важно знать по этому вопросу: {script['body'].strip()}"
        "\n\nЕсли нужна более точная информация по вашему случаю — нажмите "
        "«Оператор», и диалог будет передан в контакт-центр."
    )


def build_reply(client: dict, question: str, order) -> AssistantReply:
    scripts = load_scripts()
    top = score_scripts(question, scripts)[: settings.top_k]

    q_lower = question.lower()
    if any(kw in q_lower for kw in OPERATOR_KEYWORDS):
        return _escalation_reply("Понимаю, вы хотите пообщаться с живым специалистом.")

    model_answer: str | None = None
    model_error: str | None = None
    if gigachat.is_configured:
        context = (
            f"КЛИЕНТ: {client['name']} ({client.get('company') or 'частное лицо'}), "
            f"договор №{client.get('contract_number')}.\n"
            f"ЗАКАЗ: {_order_summary(order)}.\n"
        )
        if top:
            context += "ПОХОЖИЕ СКРИПТЫ КОНТАКТ-ЦЕНТРА:\n" + "\n---\n".join(
                f"«{s['title']}»: {s['body']}" for s, _ in top
            )
        try:
            model_answer = gigachat.chat([
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": f"{context}\n\nВОПРОС КЛИЕНТА: {question}"},
            ])
        except GigaChatError as exc:
            model_error = str(exc)
            log.warning("GigaChat недоступен, запасной режим по скриптам: %s", exc)

    if model_answer:
        # уверенность: модель ответила + похожесть скриптов как бонус
        confidence = 0.9 if top else 0.55
        if top and top[0][1] >= 0.5:
            confidence = 0.95
        return AssistantReply(
            content=model_answer,
            confidence=confidence,
            matched=[{"title": s["title"], "score": sc} for s, sc in top],
            source="gigachat",
        )

    # Демо-режим (нет ключа GigaChat либо модель недоступна)
    stub = _stub_answer(question, order, top)
    if stub:
        confidence = min(0.6 + top[0][1] * 0.3, 0.9)
        note = (
            "\n\n(Ответ сформирован по скриптам контакт-центра без привлечения ИИ-модели.)"
            if model_error else ""
        )
        return AssistantReply(
            content=stub + note,
            confidence=round(confidence, 2),
            matched=[{"title": s["title"], "score": sc} for s, sc in top],
            source="stub",
        )

    return _escalation_reply(
        "К сожалению, у меня нет достаточно данных, чтобы уверенно ответить на этот вопрос."
    )
