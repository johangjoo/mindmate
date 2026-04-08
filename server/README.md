# Server

Mindmate server is a local FastAPI backend backed by MongoDB.

## Purpose

- Store user profile data in `users`
- Store raw conversations in `interactions`
- Store daily diary text in `diaries`
- Store daily task text in `tasks`
- Provide simple lookup APIs for the voice client or Realtime tools

## Collections

- `users`
  - One document per user
  - Fields: `user_id`, `user_name`, `age`, `birth_date`, `persona`, `robot_name`, `job`, `living_info`, `location`
- `interactions`
  - One document per `user_id + interaction_date`
  - Fields: `user_id`, `interaction_date`, `conversation_text`
  - Daily raw conversation is appended into `conversation_text`
- `diaries`
  - One document per `user_id + diary_date`
  - Fields: `user_id`, `diary_date`, `diary_text`
  - Daily diary text is appended into `diary_text`
- `tasks`
  - One document per `user_id + task_date`
  - Fields: `user_id`, `task_date`, `task_text`
  - Daily task text is appended into `task_text`

## Run

```powershell
C:\Mindmate\.venv\Scripts\python.exe -m uvicorn server.main:app --reload
```

## Main Endpoints

- `GET /health`
- `GET /health/db`
- `POST /users`
- `POST /users/import-test-file`
- `GET /users`
- `GET /users/{user_id}`
- `POST /users/{user_id}/ingest-text`
- `GET /users/{user_id}/interactions`
- `POST /users/{user_id}/diaries`
- `GET /users/{user_id}/diaries`
- `POST /users/{user_id}/tasks`
- `GET /users/{user_id}/tasks`
- `GET /users/{user_id}/context`

## Notes

- `memory_summaries` is no longer used by the server code.
- Existing old collections in MongoDB are not deleted automatically.
- To inspect stored data directly, connect MongoDB Compass to `mongodb://localhost:27017`.
