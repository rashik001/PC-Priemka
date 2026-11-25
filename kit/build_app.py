"""Собрать «Программа приёмки.html»: вшить библиотеки, чтобы работало без интернета."""
import pathlib
k = pathlib.Path(__file__).parent
html = (k / "app" / "app.html").read_text(encoding="utf-8")
vendor = "".join(f"<script>/* {p.name} */\n{p.read_text(encoding='utf-8')}\n</script>\n"
                 for p in sorted((k / "vendor").glob("*.js")))
(k / "Программа приёмки.html").write_text(html.replace("<!--VENDOR-->", vendor), encoding="utf-8")
print("ok")
