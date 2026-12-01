CREATE DATABASE IF NOT EXISTS travel_agent
  CHARACTER SET utf8mb4
  COLLATE utf8mb4_0900_ai_ci;

USE travel_agent;

CREATE TABLE IF NOT EXISTS users (
  id VARCHAR(64) NOT NULL,
  display_name VARCHAR(120) NOT NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS trips (
  id VARCHAR(64) NOT NULL,
  user_id VARCHAR(64) NOT NULL,
  title VARCHAR(200) NOT NULL,
  status VARCHAR(32) NOT NULL,
  request JSON NULL,
  draft JSON NULL,
  plan JSON NULL,
  plan_version INT NOT NULL,
  tool_results JSON NOT NULL,
  budget JSON NULL,
  warnings JSON NOT NULL,
  issues JSON NOT NULL,
  missing_fields JSON NOT NULL,
  clarification TEXT NULL,
  active_run_id VARCHAR(64) NULL,
  resumable_run_id VARCHAR(64) NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  KEY ix_trips_updated_at (updated_at),
  CONSTRAINT fk_trips_user FOREIGN KEY (user_id) REFERENCES users (id)
    ON DELETE RESTRICT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS messages (
  id VARCHAR(64) NOT NULL,
  trip_id VARCHAR(64) NOT NULL,
  seq INT NOT NULL,
  role VARCHAR(16) NOT NULL,
  kind VARCHAR(32) NOT NULL,
  content TEXT NOT NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  UNIQUE KEY uq_messages_trip_seq (trip_id, seq),
  KEY ix_messages_trip_seq (trip_id, seq),
  CONSTRAINT fk_messages_trip FOREIGN KEY (trip_id) REFERENCES trips (id)
    ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS runs (
  id VARCHAR(64) NOT NULL,
  trip_id VARCHAR(64) NOT NULL,
  status VARCHAR(32) NOT NULL,
  mode VARCHAR(16) NOT NULL,
  started_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  finished_at DATETIME NULL,
  error TEXT NULL,
  error_code VARCHAR(64) NULL,
  metrics JSON NULL,
  state JSON NULL,
  checkpoint_thread_id VARCHAR(64) NULL,
  changed_days JSON NOT NULL,
  PRIMARY KEY (id),
  KEY ix_runs_trip_started (trip_id, started_at),
  CONSTRAINT fk_runs_trip FOREIGN KEY (trip_id) REFERENCES trips (id)
    ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS plans (
  trip_id VARCHAR(64) NOT NULL,
  version INT NOT NULL,
  status VARCHAR(32) NOT NULL,
  payload JSON NOT NULL,
  changed_days JSON NOT NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (trip_id, version),
  CONSTRAINT fk_plans_trip FOREIGN KEY (trip_id) REFERENCES trips (id)
    ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
