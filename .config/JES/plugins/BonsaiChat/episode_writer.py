import asyncio, json, time, hashlib, os, threading
from pathlib import Path
from typing import Optional

class EpisodeWriter:
    def __init__(self, path: str, surprise_threshold: float = 1.5,
                 batch_size: int = 10, flush_interval: float = 5.0,
                 max_bytes: int = 50 * 1024 * 1024,
                 ttl_base_days: int = 7, ttl_multiplier: float = 3.0):
        self.path = Path(path)
        self.stats_path = self.path.with_name("episode_stats.json")
        self.threshold = surprise_threshold
        self.batch_size = batch_size
        self.flush_interval = flush_interval
        self.max_bytes = max_bytes
        self.ttl_base = ttl_base_days * 86400
        self.ttl_mult = ttl_multiplier
        
        self.queue: asyncio.Queue = asyncio.Queue()
        self.prev_hash = self._last_hash()
        if not self.path.exists():
            with open(self.path, "w", encoding="utf-8") as f:
                pass
        self._task: Optional[asyncio.Task] = None
        
        self.stats_lock = threading.Lock()
        self.stats = self._load_stats()

    def _load_stats(self):
        if not self.stats_path.exists():
            return {}
        try:
            with open(self.stats_path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}

    def _save_stats(self):
        with self.stats_lock:
            try:
                valid_hashes = set()
                if self.path.exists():
                    with open(self.path, "r", encoding="utf-8") as f:
                        for line in f:
                            try:
                                valid_hashes.add(json.loads(line)["hash"])
                            except:
                                pass
                
                clean_stats = {k: v for k, v in self.stats.items() if k in valid_hashes}
                with open(self.stats_path, "w", encoding="utf-8") as f:
                    json.dump(clean_stats, f, ensure_ascii=False, indent=2)
            except Exception as e:
                self._log_internal(f"Failed to save stats: {e}")

    def _log_internal(self, msg):
        try:
            with open("/tmp/jes_episode_writer.log", "a", encoding="utf-8") as f:
                f.write(time.strftime("[%Y-%m-%d %H:%M:%S] ") + msg + "\n")
        except Exception:
            pass

    def touch_episode(self, episode_hash: str):
        with self.stats_lock:
            if episode_hash not in self.stats:
                self.stats[episode_hash] = {"access_count": 0, "last_accessed": time.time()}
            self.stats[episode_hash]["access_count"] += 1
            self.stats[episode_hash]["last_accessed"] = time.time()

    def _last_hash(self) -> str:
        if not self.path.exists() or self.path.stat().st_size == 0:
            return "0" * 64
        try:
            with open(self.path, "r+", encoding="utf-8") as f:
                lines = f.readlines()
                for i in range(len(lines) - 1, -1, -1):
                    line = lines[i].strip()
                    if not line: continue
                    try:
                        data = json.loads(line)
                        if "hash" in data:
                            if i < len(lines) - 1:
                                f.seek(0)
                                f.writelines(lines[:i+1])
                                f.truncate()
                                self._log_internal(f"M1: Truncated corrupted tail")
                            return data["hash"]
                    except json.JSONDecodeError:
                        continue
                raise RuntimeError("CHAIN BROKEN: No valid hash found.")
        except FileNotFoundError:
            return "0" * 64
        except Exception as e:
            raise RuntimeError(f"CHAIN BROKEN: {e}")

    async def _rotate(self):
        archive = self.path.with_name(f"episodes_{int(time.time())}.jsonl")
        self.path.rename(archive)
        genesis = {
            "ts": round(time.time(), 3),
            "role": "system",
            "content": "[genesis]",
            "surprise_score": 0.0,
            "session_id": "system",
            "hash_prev": self.prev_hash
        }
        payload = json.dumps(genesis, sort_keys=True, ensure_ascii=False)
        h = hashlib.sha256(payload.encode()).hexdigest()
        genesis["hash"] = h
        
        def _write_genesis():
            with open(self.path, "w", encoding="utf-8") as f:
                f.write(json.dumps(genesis, ensure_ascii=False) + "\n")
                f.flush()
                os.fsync(f.fileno())
        await asyncio.to_thread(_write_genesis)
        self.prev_hash = h

    async def start(self):
        self._task = asyncio.create_task(self._run())

    async def enqueue(self, role: str, content: str, surprise: float, session_id: str = "default", bypass_gate: bool = False, extra: dict = None):
        if not bypass_gate and surprise < self.threshold:
            return
        item = {
            "ts": round(time.time(), 3),
            "role": role,
            "content": content,
            "surprise_score": surprise,
            "session_id": session_id,
            "hash_prev": self.prev_hash
        }
        if extra:
            item.update(extra)
        await self.queue.put(item)

    async def enqueue_force(self, role: str, content: str, session_id: str = "system"):
        await self.enqueue(role, content, 0.0, session_id=session_id, bypass_gate=True)

    async def _run(self):
        batch = []
        last_flush = time.time()
        while True:
            try:
                try:
                    item = await asyncio.wait_for(self.queue.get(), timeout=self.flush_interval)
                    batch.append(item)
                except asyncio.TimeoutError:
                    pass
                
                if len(batch) >= self.batch_size or (time.time() - last_flush) >= self.flush_interval:
                    if batch:
                        try:
                            await self._write_batch(batch)
                        except Exception as e:
                            self._log_internal(f"C3: Failed to write batch: {e}")
                        finally:
                            for _ in batch:
                                self.queue.task_done()
                            batch = []
                            last_flush = time.time()
            except Exception as e:
                self._log_internal(f"C3: Run loop exception: {e}")
                batch = []
                await asyncio.sleep(1)

    def _write_batch_sync(self, batch: list):
        with open(self.path, "a", encoding="utf-8") as f:
            for item in batch:
                item["hash_prev"] = self.prev_hash
                payload = json.dumps(item, sort_keys=True, ensure_ascii=False)
                h = hashlib.sha256(payload.encode()).hexdigest()
                item["hash"] = h
                f.write(json.dumps(item, ensure_ascii=False) + "\n")
                self.prev_hash = h
            f.flush()
            os.fsync(f.fileno())

    async def _write_batch(self, batch: list):
        if self.path.exists() and self.path.stat().st_size > self.max_bytes:
            await self._rotate()
        await asyncio.to_thread(self._write_batch_sync, batch)

    def compact_sync(self):
        if not self.path.exists():
            return

        now = time.time()
        valid_items = []
        
        with open(self.path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line: continue
                try:
                    item = json.loads(line)
                    if item.get("content") == "[genesis]":
                        valid_items.append(item)
                        continue
                        
                    h = item.get("hash", "")
                    stat = self.stats.get(h, {"access_count": 0, "last_accessed": item.get("ts", now)})
                    
                    multiplier = 1.0 + (stat["access_count"] * 0.5)
                    ttl_seconds = (self.ttl_base + (item.get("surprise_score", 0.0) * self.ttl_mult * 86400)) * multiplier
                    
                    if now - stat["last_accessed"] < ttl_seconds:
                        valid_items.append(item)
                except json.JSONDecodeError:
                    continue

        prev_hash = "0" * 64
        new_lines = []
        for item in valid_items:
            item["hash_prev"] = prev_hash
            item.pop("hash", None)
            payload = json.dumps(item, sort_keys=True, ensure_ascii=False)
            h = hashlib.sha256(payload.encode()).hexdigest()
            item["hash"] = h
            new_lines.append(json.dumps(item, ensure_ascii=False) + "\n")
            prev_hash = h
            
        self.prev_hash = prev_hash
        
        with open(self.path, "w", encoding="utf-8") as f:
            f.writelines(new_lines)
            f.flush()
            os.fsync(f.fileno())
            
        self._save_stats()
        self._log_internal(f"Compaction complete. Left {len(valid_items)} items.")

    async def compact(self):
        await asyncio.to_thread(self.compact_sync)

    async def aclose(self):
        try:
            await asyncio.wait_for(self.queue.join(), timeout=5.0)
        except asyncio.TimeoutError:
            self._log_internal("C4: aclose timeout waiting for queue.join()")
        finally:
            if self._task:
                self._task.cancel()
            self._save_stats()

    def stop(self):
        if self._task:
            self._task.cancel()
