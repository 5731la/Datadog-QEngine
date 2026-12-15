.PHONY: install

install:
	install -D -m 0755 collector/qengine_exporter.py /usr/local/bin/qengine_exporter.py
	install -D -m 0644 collector/qengine-exporter.service /etc/systemd/system/qengine-exporter.service
	systemctl daemon-reload
	systemctl enable --now qengine-exporter.service
