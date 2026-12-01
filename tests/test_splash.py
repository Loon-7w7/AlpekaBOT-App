"""Pantalla de carga: muestra el paso actual y la barra no se sale de 0..1."""

from alpekabot.ui.splash import Splash


def test_la_pantalla_de_carga_muestra_el_paso_y_se_cierra(qt_app):
    splash = Splash()
    splash.start()
    assert splash.isVisible() and splash.isWindow()
    splash.step("Cargando módulos…", 0.1)
    assert (splash.text, splash.value) == ("Cargando módulos…", 0.1)
    splash.step("Listo", 7)
    assert splash.value == 1.0
    splash.close()
    assert not splash.isVisible()
