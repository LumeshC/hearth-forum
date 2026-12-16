PYTHON ?= python3

.PHONY: test demo ui rest scale

test:
	$(PYTHON) -m unittest discover -s tests -v

demo:
	$(PYTHON) run.py demo

ui:
	$(PYTHON) rest_server.py --demo --port 8080

rest:
	$(PYTHON) rest_demo.py

scale:
	$(PYTHON) run.py scale
