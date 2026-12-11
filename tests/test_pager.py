"""Paginación de las listas: de 10 en 10, con vuelta a la página 1 al cambiar el filtro."""

from alpekabot.ui.pager import Pager, page_slots


def test_corta_de_diez_en_diez_y_oculta_la_barra_si_cabe_todo(qt_app):
    pager = Pager()
    assert pager.slice(list(range(7))) == list(range(7)) and not pager.isVisibleTo(pager)
    items = list(range(25))
    assert pager.slice(items) == items[:10]
    pager.go(2)
    assert pager.slice(items) == items[20:]            # la última página, con los 5 que sobran
    assert pager.start_index() == 20


def test_otro_filtro_vuelve_a_la_pagina_uno_y_borrar_retrocede(qt_app):
    pager = Pager()
    items = list(range(25))
    pager.slice(items, key="a")
    pager.go(2)
    assert pager.slice(items, key="a") == items[20:]    # mismo filtro: se queda donde estaba
    assert pager.slice(items, key="b") == items[:10]    # otro filtro: página 1
    pager.go(2)
    assert pager.slice(items[:20], key="b") == items[10:20]  # se vació la última página: retrocede sola


def test_avisa_al_cambiar_de_pagina(qt_app):
    pager = Pager()
    pager.slice(list(range(30)))
    seen = []
    pager.changed.connect(lambda: seen.append(pager.page))
    pager.go(1)
    pager.go(1)    # la misma: no avisa
    pager.go(99)   # fuera de rango: va a la última
    assert seen == [1, 2]


def test_botones_con_puntos_suspensivos():
    assert page_slots(4, 0) == [0, 1, 2, 3, 4]
    assert page_slots(9, 0) == [0, 1, None, 9]
    assert page_slots(9, 5) == [0, None, 4, 5, 6, None, 9]
    assert page_slots(9, 9) == [0, None, 8, 9]
