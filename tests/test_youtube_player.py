from alpekabot.ui.youtube_player import WebPlayer


def test_pasar_a_un_video_de_la_pagina_de_youtube_detiene_el_incrustado(monkeypatch):
    """Bug: el incrustado seguía sonando con la canción anterior y se oían dos a la vez."""
    p = WebPlayer()
    sent, opened = [], []
    monkeypatch.setattr(p, "_embed_js", sent.append)
    monkeypatch.setattr(p, "_open_watch", opened.append)
    p.load("aaaaaaaaaaa", 50)                    # suena en el incrustado
    p._watch_only.add("bbbbbbbbbbb")
    p.load("bbbbbbbbbbb", 50)                    # «Siguiente» → vídeo que solo va en youtube.com
    assert sent[-1] == "stopVideo()" and opened == ["bbbbbbbbbbb"]


def test_la_pagina_de_youtube_se_carga_con_la_primera_cancion():
    p = WebPlayer()
    p._port = 1  # como si el servidor ya estuviera en marcha (no hace falta que responda)
    p.stop()
    p.pause()
    assert not p._loaded and p._pending == []   # parar o pausar no despierta a Chromium
    p.load("aaaaaaaaaaa", 50)
    assert p._loaded and p._pending == ["loadVideo(\"aaaaaaaaaaa\", 50)"]


def test_se_descarta_tras_un_rato_parado_y_vuelve_con_la_siguiente():
    p = WebPlayer()
    p._port = 1
    p.load("aaaaaaaaaaa", 50)
    p.stop()
    assert p._idle.isActive()                    # arranca la cuenta atrás de inactividad
    p.load("bbbbbbbbbbb", 50)
    assert not p._idle.isActive()                # pedir música la cancela
    p.stop()
    p._discard()
    assert not p._loaded and not p._ready and p._pending == []
    p.load("ccccccccccc", 50)                    # la siguiente canción vuelve a cargar la página
    assert p._loaded and p._pending == ["loadVideo(\"ccccccccccc\", 50)"]
