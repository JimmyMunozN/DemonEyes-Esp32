# DemonEyes-Esp32
Animated eyes Esp32 (240 x 240)  

![Diseños de expresiones](docs/media/EyesDesign.png)

Este proyecto combina perfiles de expresión (`neutral`, `blink`, `listen`, `think`, `happy`, etc.), contornos vectoriales (`shapes.json`) y efectos dinámicos (`liebe_fx.h`) con un simulador local para iterar antes de flashear.

## Características
* Expresiones y variantes visuales (incluyendo estados asimétricos).
* Simulador de escritorio en Python (`pygame`) para probar estados y efectos sin hardware.
* Firmware modular para ESP32 con PlatformIO (`firmware/`).
* Pipeline de recursos y contornos (`assets/` y `tools/`).

![Animación de ojos](docs/media/EyesAnimation.gif)

## Estructura del proyecto
* `assets/` — recursos gráficos y `manifest.json` (configuración de cada variante)
* `firmware/` — cabeceras (`liebe_fx.h`, `liebe_shapes.h`), fuentes y `platformio.ini`
* `tools/` — simulador (`simulator_pc.py`), renderizado, extracción de contornos
* `requirements.txt` - librerias y paquetes necesarios para el simulador
* `docs/media/` — `EyesDesign.png` y `EyesAnimationV2.gif` medios que muestran el funcionamiento

## Simulador en PC
```bash
python -m venv .venv
# Activa el entorno según el sistema
pip install -r tools/requirements.txt
python tools/simulator_pc.py
```

Atajos principales: `1`–`7` (estados), `A` (asimetría), `B` (parpadeo), `P` (pulso), `E` (estela), `F` (fondo), `ESC` (salir).

## Firmware (ESP32)
1. Abre `firmware/` en VS Code con PlatformIO.
2. Revisa `platformio.ini` y los pines/parámetros de pantalla.
3. Compila y sube al ESP32.

## Hardware
* Microcontrolador: ESP32
* Pantallas / drivers: Display Tft 1.28p 240x240
