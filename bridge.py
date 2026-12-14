"""Compatibilidad histórica: este archivo ya no inicia otro servidor.

Ejecuta únicamente:
    python bascula_app.py

Ambos scripts anteriores levantaban Flask en 127.0.0.1:8766 y no podían
funcionar simultáneamente. Se conserva este archivo para mostrar una
instrucción clara si se intenta ejecutar por error.
"""

if __name__ == "__main__":
    print(
        "Este puente está retirado para evitar dos servidores en el puerto 8766. "
        "Ejecuta únicamente: python bascula_app.py"
    )
