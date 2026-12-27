from motor.motor_asyncio import AsyncIOMotorClient as MongoClient
from config import DB_URI, DB_NAME, OWNER_ID
from datetime import datetime, timezone


class Database:
    def __init__(self):
        self.client = MongoClient(DB_URI)
        self.db = self.client[DB_NAME]
        self.us = self.db["User-Settings"]
        self.admin = self.db["Admins"]
        self.jobs = self.db["Encode-Jobs"]


    async def create_job(self, job_id: str, *, source_chat_id: int, source_message_id: int, status_message_id: int, parsed: dict):
        now = datetime.now(timezone.utc)
        await self.jobs.insert_one({
            "_id": job_id,
            "source_chat_id": int(source_chat_id),
            "source_message_id": int(source_message_id),
            "status_message_id": int(status_message_id),
            "parsed": parsed,
            "status": "queued",
            "created_at": now,
            "updated_at": now,
        })

    async def get_job(self, job_id: str):
        return await self.jobs.find_one({"_id": job_id})

    async def set_job_status(self, job_id: str, status: str, **extra):
        values = {"status": status, "updated_at": datetime.now(timezone.utc), **extra}
        await self.jobs.update_one({"_id": job_id}, {"$set": values})

    async def recover_jobs_after_restart(self):
        """Mark the old in-flight task interrupted and return queued task IDs oldest-first."""
        now = datetime.now(timezone.utc)
        await self.jobs.update_many(
            {"status": {"$in": ["downloading", "encoding", "uploading", "processing"]}},
            {"$set": {
                "status": "interrupted",
                "updated_at": now,
                "finished_at": now,
                "error": "Service restarted while this task was active.",
            }},
        )
        cursor = self.jobs.find({"status": "queued"}).sort("created_at", 1)
        return [doc["_id"] async for doc in cursor]

    async def set_data(self, col, id, var, value):
        await col.update_one({"_id": int(id)}, {"$set": {var: value}}, upsert=True)

    async def get_data(self, col, id, var):
        doc = await col.find_one({"_id": int(id)})
        return doc.get(var) if doc else None

    async def if_exist(self, col, id):
        count = await col.count_documents({"_id": int(id)})
        return count > 0

    def new_user(self, id):
        return dict(
            _id=int(id),
            qual="720p",
            format="{season}x{episode}-{quality}.mkv",
            thumb=None,
            watermark="Uploaded By @DonghuaWorld4me",
            position="top-left",
            metadata="Encoded By @DonghuaWorld4me",
        )

    async def add_user(self, id):
        if not await self.if_exist(self.us, id):
            await self.us.insert_one(self.new_user(id))

    async def full_userbase(self):
        user_docs = self.us.find()
        user_ids = []
        async for doc in user_docs:
            user_ids.append(doc["_id"])
        return user_ids

    def new_admin(self, id):
        return {"_id": int(id)}

    async def add_admin(self, id):
        if not await self.if_exist(self.admin, id):
            await self.admin.insert_one(self.new_admin(id))

    async def del_admin(self, user_id: int):
        await self.admin.delete_one({"_id": int(user_id)})

    async def full_adminbase(self):
        user_docs = self.admin.find()
        user_ids = [OWNER_ID]
        async for doc in user_docs:
            if doc["_id"] not in user_ids:
                user_ids.append(doc["_id"])
        return user_ids


db = Database()
