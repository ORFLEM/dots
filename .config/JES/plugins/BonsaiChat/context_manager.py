import httpx
import asyncio
import json
import os
import re
import time
import difflib
from pydantic import BaseModel
from typing import List

class Message(BaseModel):
    role: str
    content: str

STOP_WORDS = {
    "и", "в", "во", "не", "что", "он", "на", "я", "с", "со", "как", "а", "то", "все", "она", "так", "его", "но", "да", "ты", "к", "у", "же", "вы", "за", "бы", "по", "только", "ее", "мне", "было", "вот", "от", "меня", "еще", "нет", "о", "из", "ему", "теперь", "когда", "даже", "ну", "вдруг", "ли", "если", "уже", "или", "ни", "быть", "был", "него", "до", "вас", "нибудь", "опять", "уж", "вам", "ведь", "там", "потом", "себя", "ничего", "ей", "может", "они", "тут", "где", "есть", "надо", "ней", "для", "мы", "тебя", "их", "чем", "была", "сам", "чтоб", "без", "будто", "чего", "раз", "тоже", "себе", "под", "будет", "ж", "тогда", "кто", "этот", "того", "потому", "этого", "какой", "совсем", "ним", "здесь", "этом", "один", "почти", "мой", "тем", "чтобы", "нее", "сейчас", "были", "куда", "зачем", "сказать", "всех", "никогда", "сегодня", "можно", "при", "наконец", "два", "об", "другой", "хоть", "после", "над", "больше", "тот", "через", "эти", "нас", "про", "всего", "них", "какая", "много", "разве", "три", "эту", "моя", "впрочем", "хорошо", "свою", "этой", "перед", "иногда", "лучше", "чуть", "том", "нельзя", "такой", "им", "более", "всегда", "конечно", "всю", "между",
    "the", "a", "an", "and", "or", "but", "is", "are", "was", "were", "be", "been", "being", "in", "on", "at", "to", "for", "with", "by", "about", "against", "between", "into", "through", "during", "before", "after", "above", "below", "to", "from", "up", "down", "in", "out", "on", "off", "over", "under", "again", "further", "then", "once", "here", "there", "when", "where", "why", "how", "all", "any", "both", "each", "few", "more", "most", "other", "some", "such", "no", "nor", "not", "only", "own", "same", "so", "than", "too", "very", "s", "t", "can", "will", "just", "don", "should", "now", "i", "you", "he", "she", "it", "we", "they", "me", "him", "her", "us", "them", "my", "your", "his", "its", "our", "their"
}

def simple_stem(word):
    for suffix in ["ами", "ями", "ов", "ев", "ий", "ый", "ая", "ое", "ые", "ие", "ую", "юю", "ем", "ом", "ах", "ях", "ия", "ию", "ей", "ой", "ам", "ям", "ать", "ять", "ить", "еть", "уть", "ют", "ут", "ит", "ат", "ят", "ла", "ло", "ли", "а", "я", "ы", "и", "у", "ю", "е", "о"]:
        if len(word) > len(suffix) + 2 and word.endswith(suffix):
            return word[:-len(suffix)]
    for suffix in ["ing", "ed", "es", "s", "ly", "er", "est"]:
        if len(word) > len(suffix) + 2 and word.endswith(suffix):
            return word[:-len(suffix)]
    return word

def get_valid_stems(text):
    words = re.findall(r'\w+', text.lower())
    return {simple_stem(w) for w in words if w not in STOP_WORDS and len(w) >= 3}

def log_debug(msg):
    try:
        with open("/tmp/jes_memory_debug.log", "a", encoding="utf-8") as f:
            f.write(time.strftime("[%Y-%m-%d %H:%M:%S] ") + str(msg) + "\n")
    except Exception:
        pass

class ContextManager:
    def __init__(self, llama_url: str, model_name: str, episode_writer, max_tokens: int = 8192,
                 memory_budget: int = 2000, summary_budget: int = 1000,
                 ttl_user_days: int = 30, ttl_project_days: int = 7):
        self.llama_url = llama_url
        self.model_name = model_name
        self.tokenize_url = llama_url + "/tokenize"
        self.writer = episode_writer
        self.max_tokens = max_tokens
        self.memory_budget = memory_budget
        self.summary_budget = summary_budget
        self.ttl_user = ttl_user_days * 86400
        self.ttl_project = ttl_project_days * 86400
        
        self.pinned: List[Message] = []
        self.recent: List[Message] = []
        self.summary: str = ""
        self.raw_evicted: List[Message] = []
        
        self.semantic_file = os.path.join(os.path.dirname(self.writer.path), "semantic_memory.json")
        
        self.facts = {"user": {}, "project": {}}
        self.facts = self._load_facts()
        if not os.path.exists(self.semantic_file):
            self._save_facts()
        
        self._last_extract_time = 0
        log_debug("[Init] ContextManager created")

    def _load_facts(self):
        if os.path.exists(self.semantic_file):
            try:
                with open(self.semantic_file, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    if "user" in data and data["user"] and not isinstance(next(iter(data["user"].values())), dict):
                        return {"user": {}, "project": {}}
                    return data
            except Exception as e:
                log_debug(f"[LoadFacts Error] {e}")
        return {"user": {}, "project": {}}

    def _save_facts(self):
        now = time.time()
        for cat in ("user", "project"):
            valid_facts = {}
            for k, v in self.facts[cat].items():
                base_ttl = self.ttl_user if cat == "user" else self.ttl_project
                multiplier = 1.0 + (v.get("access_count", 0) * 0.5)
                max_age = base_ttl * multiplier
                if now - v.get("last_accessed", now) < max_age:
                    valid_facts[k] = v
            self.facts[cat] = valid_facts
            
        try:
            with open(self.semantic_file, "w", encoding="utf-8") as f:
                json.dump(self.facts, f, ensure_ascii=False, indent=2)
            log_debug(f"[SaveFacts] user:{len(self.facts['user'])} project:{len(self.facts['project'])}")
        except Exception as e:
            log_debug(f"[SaveFacts Error] {e}")

    def _is_valid_fact(self, key, value):
        if not isinstance(key, str) or not isinstance(value, str): return False
        key = key.strip(); value = value.strip()
        if len(key) < 2 or len(value) < 3: return False
        if key.lower() == value.lower(): return False
        if len(value) > 200: return False
        command_verbs = ("создай", "напиши", "запиши", "попробуй", "сделай", "выполни", "запусти", "открой", "найди", "прочитай", "покажи", "проверь", "исправь", "забудь")
        if any(value.lower().startswith(v) for v in command_verbs): return False
        code_markers = ("def ", "import ", "print(", "return ", "if __name__", "class ", "for ", "while ", "lambda ", "split()", "()", "[]", "{}")
        if any(marker in value for marker in code_markers): return False
        if value.endswith("?") or value.lower().startswith(("как ", "что ", "где ", "когда ", "почему ", "зачем ", "какой ")): return False
        if value.lower() in ("list", "dict", "string", "int", "float", "bool", "none", "true", "false", "null", "code", "text", "variable"): return False
        generic_keys = ("ключ", "значение", "файл", "папка", "код", "текст", "строка", "функция", "переменная", "блок", "вызов", "параметр")
        if key.lower() in generic_keys and len(value) > 30: return False
        return True

    def _process_fact(self, new_key, new_val, category="user"):
        now = time.time()
        target_dict = self.facts.get(category, {})
        matched_key = None
        for k, v_obj in target_dict.items():
            key_ratio = difflib.SequenceMatcher(None, k.lower(), new_key.lower()).ratio()
            val_ratio = difflib.SequenceMatcher(None, v_obj.get("value", "").lower(), new_val.lower()).ratio()
            if key_ratio > 0.7 or val_ratio > 0.8:
                matched_key = k; break
        if matched_key:
            if target_dict[matched_key]["value"] != new_val:
                target_dict[matched_key]["value"] = new_val
                log_debug(f"[Fact Update] {matched_key}: {new_val}")
            target_dict[matched_key]["last_accessed"] = now
            target_dict[matched_key]["access_count"] = target_dict[matched_key].get("access_count", 0) + 1
            return True
        else:
            target_dict[new_key] = {"value": new_val, "last_accessed": now, "access_count": 0}
            log_debug(f"[Fact Add] {new_key}: {new_val}")
            return True

    async def count_tokens(self, text: str) -> int:
        try:
            async with httpx.AsyncClient(timeout=2.0) as client:
                r = await client.post(self.tokenize_url, json={"content": text})
                r.raise_for_status()
                return len(r.json()["tokens"])
        except Exception:
            return int(len(text) / 3.3)

    def add_user(self, content: str):
        self.recent.append(Message(role="user", content=content))

    def add_assistant(self, content: str):
        self.recent.append(Message(role="assistant", content=content))

    async def retrieve_memory(self, query: str) -> str:
        if not os.path.exists(self.writer.path): 
            log_debug("[RAG] No episodes file")
            return ""
        query_stems = get_valid_stems(query)
        if not query_stems: 
            log_debug("[RAG] Empty query stems")
            return ""

        scored_lines = []
        try:
            with open(self.writer.path, "r", encoding="utf-8") as f:
                lines = f.readlines()
                total_lines = len(lines)
                for idx, line in enumerate(lines):
                    try:
                        data = json.loads(line)
                        content = data.get("content", "")
                        content_stems = get_valid_stems(content)
                        if not content_stems: continue
                        overlap = len(query_stems.intersection(content_stems))
                        if overlap > 0:
                            density = overlap / max(1, len(content_stems))
                            recency_bonus = (idx / total_lines) * 0.5
                            score = overlap + (density * 2) + recency_bonus
                            scored_lines.append((score, content, data.get("hash")))
                    except Exception: pass
        except Exception as e:
            log_debug(f"[RAG Error] {e}")

        scored_lines.sort(key=lambda x: x[0], reverse=True)
        top_memories = []
        for item in scored_lines[:3]:
            top_memories.append(item[1])
            if item[2]: self.writer.touch_episode(item[2])

        if not top_memories: 
            log_debug(f"[RAG] No matches for '{query[:50]}'")
            return ""
        log_debug(f"[RAG] Found {len(top_memories)} memories for '{query[:50]}'")
        return "[Релевантные воспоминания]:\n" + "\n---\n".join(top_memories)

    async def build(self, user_input: str) -> List[dict]:
        if user_input:
            self.recent.append(Message(role="user", content=user_input))
        
        query_text = ""
        for m in reversed(self.recent):
            if m.role == "user":
                query_text = m.content
                break
                
        retrieved = await self.retrieve_memory(query_text) if query_text else ""

        while True:
            parts = []
            for m in self.pinned:
                parts.append(m.content)
            
            facts_str = "[Факты о пользователе]:\n"
            if self.facts.get("user"):
                facts_str += "\n".join([f"- {k}: {v.get('value')}" for k, v in self.facts["user"].items()]) + "\n"
            else:
                facts_str += "(пока пусто)\n"
            
            facts_str += "[Факты о проекте/окружении]:\n"
            if self.facts.get("project"):
                facts_str += "\n".join([f"- {k}: {v.get('value')}" for k, v in self.facts["project"].items()])
            else:
                facts_str += "(пока пусто)"
            
            parts.append(facts_str)
            
            if retrieved: parts.append(retrieved)
            if self.summary: parts.append(f"[Сводка текущего диалога]: {self.summary}")
            for m in self.recent: parts.append(f"{m.role}: {m.content}")
            
            full = "\n".join(parts)
            estimated_tokens = len(full) // 3.3
            
            if estimated_tokens <= self.max_tokens - 100: break
            
            if len(self.recent) > 2:
                old = self.recent.pop(0)
                self.raw_evicted.append(old)
                temp = self.summary + " " + " ".join([m.content for m in self.raw_evicted])
                while len(temp) // 3.3 > self.summary_budget:
                    sentences = temp.split(". ")
                    if len(sentences) <= 1: break
                    sentences.pop(0)
                    temp = ". ".join(sentences)
                self.summary = temp.strip()
                if len(self.summary) // 3.3 > self.summary_budget:
                    await self._flush_summary_to_episodes()
            elif self.summary:
                await self._flush_summary_to_episodes()
            elif len(self.recent) > 1:
                self.raw_evicted.append(self.recent.pop(0))
            else:
                break

        final_tokens = await self.count_tokens(full)
        if final_tokens > self.max_tokens:
            self.recent = self.recent[-2:] if len(self.recent) >= 2 else self.recent
            if self.summary: await self._flush_summary_to_episodes()

        # ⬇️ ГЛАВНЫЙ ФИКС: Объединяем ВЕСЬ системный контекст в одну строку
        full_system_content = ""
        
        for m in self.pinned:
            full_system_content += m.content + "\n\n"
            
        facts_str = "[Факты о пользователе]:\n"
        if self.facts.get("user"):
            facts_str += "\n".join([f"- {k}: {v.get('value')}" for k, v in self.facts["user"].items()]) + "\n"
        else:
            facts_str += "(пока пусто)\n"
            
        facts_str += "\n[Факты о проекте/окружении]:\n"
        if self.facts.get("project"):
            facts_str += "\n".join([f"- {k}: {v.get('value')}" for k, v in self.facts["project"].items()])
        else:
            facts_str += "(пока пусто)"
            
        full_system_content += facts_str
        
        if retrieved: 
            full_system_content += "\n\n" + retrieved
        if self.summary: 
            full_system_content += f"\n\n[Сводка]: {self.summary}"

        # Создаем МАССИВ сообщений. System идет строго первым и только один раз!
        msgs = [{"role": "system", "content": full_system_content.strip()}]
        
        # ⬇️ ФИКС: Отфильтровываем любые system-сообщения из recent, чтобы они не попали после первого system
        recent_msgs = [m.model_dump() for m in self.recent if m.role != "system"]
        msgs += recent_msgs
        
        return msgs

    async def extract_facts(self):
        if time.time() - self._last_extract_time < 10: return
        self._last_extract_time = time.time()

        user_msgs = [m.content for m in self.recent[-10:] if m.role == "user" and not m.content.startswith(("[Результат", "[Система", "[файл", "[запрос", "Нейросеть прислала", "Нейросеть записывает"))]
        if not user_msgs: 
            log_debug("[Extract] No user messages")
            return
        
        log_debug(f"[Extract] Analyzing {len(user_msgs)} user messages")
        recent_text = "\n".join(user_msgs)
        prompt = (
            "Ты — строгий аналитик памяти. Твоя задача — вытащить ТОЛЬКО ДОЛГОСРОЧНЫЕ ФАКТЫ из слов ПОЛЬЗОВАТЕЛЯ.\n"
            "\n"
            "ЧТО СЧИТАЕТСЯ ФАКТОМ (сохраняй):\n"
            "- 'user': личные предпочтения ('люблю кофе', 'ненавижу Arch'), ОС ('использую NixOS'), железо ('у меня RTX 4090'), язык ('пишу на Python'), навыки, убеждения, имя.\n"
            "- 'project': названия проектов, их описание, технические стеки (например, 'JES — это оболочка на QML').\n"
            "\n"
            "ЧТО НЕ СЧИТАЕТСЯ ФАКТОМ (НЕ сохраняй):\n"
            "- Команды ('создай файл', 'напиши код', 'просто попробуй').\n"
            "- Вопросы ('как дела?', 'что делать?').\n"
            "- Жалобы ('ты не записал', 'ошибка').\n"
            "- Код и фрагменты кода ('def add()', 'split()', 'print(...)').\n"
            "- Тавтологии (когда ключ = значение, например 'ключ': 'ключ').\n"
            "- Общие определения из Википедии ('NixOS — это ОС').\n"
            "- Слова короче 3 символов.\n"
            "- Технические детали текущей задачи ('параметр: expression', 'блок: if __name__...').\n"
            "\n"
            "Формат ответа — строго JSON: {\"user\": {\"ключ\": \"значение\"}, \"project\": {\"ключ\": \"значение\"}}.\n"
            "\n"
            "ПРИМЕРЫ:\n"
            "Текст: 'Я использую NixOS и пишу на Python. Мой проект называется JES.'\n"
            "Ответ: {\"user\": {\"ОС\": \"NixOS\", \"язык\": \"Python\"}, \"project\": {\"название\": \"JES\"}}\n"
            "\n"
            "Текст: 'Создай файл calc.py и напиши там калькулятор.'\n"
            "Ответ: {\"user\": {}, \"project\": {}}\n"
            "\n"
            "Текст: 'Меня зовут Orflem, я живу в России.'\n"
            "Ответ: {\"user\": {\"имя\": \"Orflem\", \"страна\": \"Россия\"}, \"project\": {}}\n"
            "\n"
            "А теперь проанализируй:\n" + recent_text + "\n"
            "Ответ:"
        )
        
        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                r = await client.post(self.llama_url + "/v1/chat/completions", json={
                    "model": self.model_name,
                    "messages": [{"role": "user", "content": prompt}],
                    "max_tokens": 300,
                    "temperature": 0.1
                })
                text = r.json()["choices"][0]["message"]["content"]
                log_debug(f"[Extract] Model response: {text[:200]}")
                match = re.search(r'\{.*\}', text, re.DOTALL)
                if match:
                    new_facts = json.loads(match.group(0))
                    updated = False
                    for cat in ("user", "project"):
                        for k, v in new_facts.get(cat, {}).items():
                            if not self._is_valid_fact(k, v):
                                log_debug(f"[Fact Rejected] {cat}/{k}: {v[:50]}"); continue
                            if self._process_fact(k, v, cat): updated = True
                    if updated: self._save_facts()
                else:
                    log_debug(f"[Extract Error] Model did not return JSON: {text[:100]}")
        except Exception as e:
            log_debug(f"[Extract Exception] {e}")

    async def background_summarize(self):
        if not self.raw_evicted: return
        to_summarize = [m.content for m in self.raw_evicted]
        self.raw_evicted.clear()
        prompt = f"Сожми в 1-2 предложения, сохрани факты и намерения.\nПредыдущая сводка: {self.summary}\nНовые реплики: {' | '.join(to_summarize)}"
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                r = await client.post(self.llama_url + "/v1/chat/completions", json={
                    "model": self.model_name,
                    "messages": [{"role": "user", "content": prompt}],
                    "max_tokens": 150,
                    "temperature": 0.1
                })
                self.summary = r.json()["choices"][0]["message"]["content"]
        except Exception as e:
            log_debug(f"[Summarize Error] {e}")

    async def _flush_summary_to_episodes(self):
        if self.summary:
            await self.writer.enqueue_force("system", f"[summary] {self.summary}", session_id="system")
            self.summary = ""
