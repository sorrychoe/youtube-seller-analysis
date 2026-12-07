PY = python3
PORT ?= 8501

.PHONY: help web test clean

help:  ## 사용법 보기
	@grep -E '^[a-z]+:.*## ' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  make %-6s %s\n", $$1, $$2}'

web:  ## 웹 화면 실행 (Streamlit, PORT=8501)
	$(PY) -m streamlit run app.py --server.address 127.0.0.1 --server.port $(PORT)

test:  ## 계산 검증
	$(PY) test_scoring.py

clean:  ## 캐시 삭제
	rm -rf cache __pycache__
