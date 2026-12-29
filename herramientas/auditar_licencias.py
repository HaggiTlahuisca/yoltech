#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Genera el inventario de licencias, SBOM CycloneDX y requisitos bloqueados
a partir del entorno Python activo.

El programa no sustituye la revisión manual de modelos, ejecutables externos
ni bibliotecas nativas; esos componentes se mantienen en licencias/inventario_licencias.json.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import importlib.metadata as metadata
import json
from pathlib import Path

EXCLUIDOS = {
    "pip",
    "pip-licenses",
    "pipdeptree",
    "setuptools",
    "wheel",
}


def campo(distribucion: metadata.Distribution, nombre: str, predeterminado: str = "") -> str:
    valor = distribucion.metadata.get(nombre, predeterminado)
    return str(valor or predeterminado).replace("\n", " ").strip()


def licencia(distribucion: metadata.Distribution) -> str:
    valor = campo(distribucion, "License")
    if valor and valor.lower() not in {"unknown", "none"}:
        return valor
    clasificadores = [
        c.removeprefix("License :: ")
        for c in distribucion.metadata.get_all("Classifier", [])
        if c.startswith("License :: ")
    ]
    return "; ".join(clasificadores) if clasificadores else "No declarada en metadata"


def obtener_distribuciones() -> list[tuple[str, str, metadata.Distribution]]:
    resultado: list[tuple[str, str, metadata.Distribution]] = []
    vistos: set[str] = set()
    for distribucion in metadata.distributions():
        nombre = distribucion.metadata.get("Name", distribucion.name)
        if not nombre:
            continue
        clave = nombre.lower().replace("_", "-")
        if clave in EXCLUIDOS or clave in vistos or clave == "yoltech":
            continue
        vistos.add(clave)
        resultado.append((nombre, distribucion.version, distribucion))
    return sorted(resultado, key=lambda item: item[0].lower())


def filas_paquetes() -> list[dict[str, str]]:
    filas = []
    for nombre, version, distribucion in obtener_distribuciones():
        filas.append(
            {
                "componente": nombre,
                "paquete": nombre,
                "version": version,
                "tipo": "dependencia Python instalada",
                "licencia": licencia(distribucion),
                "copyright": campo(distribucion, "Author"),
                "se_distribuye_con_yoltech": "por determinar",
                "obligaciones": "Conservar el aviso y el texto de la licencia aplicable.",
                "fuente": campo(distribucion, "Home-page") or campo(distribucion, "Project-URL"),
                "accion": "Confirmar licencia en el artefacto exacto antes de distribuir.",
            }
        )
    return filas


def cargar_manuales(ruta: Path) -> list[dict[str, str]]:
    datos = json.loads(ruta.read_text(encoding="utf-8"))
    resultado = []
    for componente in datos.get("componentes_no_python", []):
        resultado.append(
            {
                "componente": componente["nombre"],
                "paquete": componente["nombre"],
                "version": componente["version"],
                "tipo": componente["tipo"],
                "licencia": componente["licencia"],
                "copyright": "Consultar la licencia del proveedor.",
                "se_distribuye_con_yoltech": str(componente["se_distribuye_con_yoltech"]),
                "obligaciones": "Conservar avisos y condiciones del proveedor.",
                "fuente": componente["origen"],
                "accion": componente["estado"],
            }
        )
    return resultado


def escribir_markdown(filas: list[dict[str, str]], destino: Path) -> None:
    encabezado = """# Inventario de licencias de terceros

Este archivo se genera desde el entorno Python activo mediante
`auditar_licencias.py`. Está redactado principalmente en español para el
público de abogados mexicanos. Los nombres de paquetes, códigos SPDX, URLs y
textos jurídicos oficiales se conservan en su forma original.

## Criterio de licencia

Yoltech se distribuye como código propio bajo `AGPL-3.0-only`. Esa declaración
no cambia ni reemplaza las licencias de terceros. Cada componente conserva su
propia licencia, avisos de copyright y obligaciones de redistribución.

## Componentes detectados

| Componente | Paquete | Versión | Tipo | Licencia SPDX o declaración | Copyright/autor | ¿Se distribuye? | Obligaciones | Fuente | Acción requerida |
|---|---|---:|---|---|---|---|---|---|---|
"""
    lineas = [encabezado]
    for fila in filas:
        valores = [fila[c].replace("|", "\\|") for c in fila]
        lineas.append("| " + " | ".join(valores) + " |\n")
    lineas.append(
        "\n## Componentes que requieren revisión manual\n\n"
        "La metadata de PyPI no es suficiente para cerrar PyMuPDF/MuPDF u otros "
        "binarios nativos. La lista de control está en `licencias/inventario_licencias.json`.\n"
    )
    destino.write_text("".join(lineas), encoding="utf-8")


def escribir_requisitos_bloqueados(destino: Path) -> int:
    distribuciones = obtener_distribuciones()
    lineas = [f"{nombre}=={version}\n" for nombre, version, _ in distribuciones]
    destino.write_text("".join(lineas), encoding="utf-8")
    return len(lineas)


def escribir_sbom(destino: Path) -> int:
    distribuciones = obtener_distribuciones()
    componentes = []
    dependencias = []
    for indice, (nombre, version, distribucion) in enumerate(distribuciones, start=1):
        bom_ref = f"requirements-L{indice}"
        slug = nombre.lower().replace("_", "-")
        licencia_str = licencia(distribucion)
        comp: dict[str, object] = {
            "bom-ref": bom_ref,
            "description": f"requirements line {indice}: {nombre}=={version}",
            "externalReferences": [
                {
                    "comment": "implicit dist url",
                    "type": "distribution",
                    "url": f"https://pypi.org/simple/{slug}/",
                }
            ],
            "name": nombre,
            "purl": f"pkg:pypi/{slug}@{version}",
            "type": "library",
            "version": version,
        }
        if licencia_str and licencia_str != "No declarada en metadata":
            comp["licenses"] = [{"expression": licencia_str}]
        componentes.append(comp)
        dependencias.append({"ref": bom_ref})
    dependencias.append({"ref": "root-component"})

    sbom = {
        "$schema": "http://cyclonedx.org/schema/bom-1.6.schema.json",
        "bomFormat": "CycloneDX",
        "specVersion": "1.6",
        "version": 1,
        "metadata": {
            "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "component": {
                "bom-ref": "root-component",
                "name": "yoltech",
                "version": "0.1.0",
                "type": "application",
                "description": "Anonimizador de documentos local enfocado en documentos legales de México.",
                "licenses": [
                    {
                        "license": {
                            "acknowledgement": "declared",
                            "id": "AGPL-3.0-only",
                        }
                    }
                ],
            },
            "tools": {
                "components": [
                    {
                        "name": "auditar_licencias.py",
                        "type": "application",
                        "version": "1.0.0",
                    }
                ]
            },
            "properties": [
                {
                    "name": "cdx:reproducible",
                    "value": "true",
                }
            ],
        },
        "components": componentes,
        "dependencies": dependencias,
    }
    destino.write_text(json.dumps(sbom, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return len(componentes)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Genera el inventario de licencias, SBOM y requisitos bloqueados de Yoltech."
    )
    parser.add_argument("--salida", type=Path, default=Path("licencias/LICENCIAS_TERCEROS.md"))
    parser.add_argument("--manual", type=Path, default=Path("licencias/inventario_licencias.json"))
    parser.add_argument("--sbom", type=Path, default=Path("licencias/SBOM.cdx.json"))
    parser.add_argument("--requisitos", type=Path, default=Path("requisitos-bloqueados.txt"))
    args = parser.parse_args()

    filas = filas_paquetes()
    if args.manual.exists():
        filas.extend(cargar_manuales(args.manual))
    escribir_markdown(filas, args.salida)
    total_sbom = escribir_sbom(args.sbom)
    total_req = escribir_requisitos_bloqueados(args.requisitos)

    print(f"Inventario escrito en {args.salida} con {len(filas)} componentes.")
    print(f"SBOM escrito en {args.sbom} con {total_sbom} componentes.")
    print(f"Requisitos bloqueados escritos en {args.requisitos} con {total_req} paquetes.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())