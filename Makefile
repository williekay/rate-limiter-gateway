.PHONY: test demo run docker-build docker-run clean

test:
	PYTHONPATH=src python3 -m unittest discover -s tests -v

demo:
	python3 scripts/demo.py

run:
	PYTHONPATH=src python3 -m rate_limiter_gateway

docker-build:
	docker build -t rate-limiter-gateway .

docker-run:
	docker run --rm -p 8080:8080 rate-limiter-gateway

clean:
	find . -name __pycache__ -type d -prune -exec rm -rf {} +
