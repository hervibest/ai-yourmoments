.DEFAULT_GOAL := start-server

QUALITY_PATHS = app_main/worker/main.py app_main/web/main.py internal/config/minio_config.py internal/config/logging_config.py \
                internal/delivery/grpc/ai_handler.py internal/dependency.py internal/publisher/jetstream.py \
                internal/repository/ai_repository.py internal/services/face_recognizer_service.py \
                internal/services/image_files.py internal/usecase tests

.PHONY: test quality
quality:
	python3 -m ruff format --check $(QUALITY_PATHS)
	python3 -m ruff check $(QUALITY_PATHS)
	python3 -m mypy --ignore-missing-imports --follow-imports=silent --explicit-package-bases $(QUALITY_PATHS)

test:
	python3 -m unittest discover -s tests -v

start-server:
	python3 -m app_main.web.main

start-worker:
	python3 -m app_main.worker.main

test-server:
	python3 -m app_main.web.test

proto-ai:
	cd internal && python3 -m grpc_tools.protoc -I./pb --python_out=. --grpc_python_out=. pb/ai.proto

proto-photo:
	cd internal && python3 -m grpc_tools.protoc -I./pb --python_out=. --grpc_python_out=. pb/photo.proto
