#!/bin/bash
set -euo pipefail

echo "╔═══════════════════════════════════════════════════════════╗"
echo "║        🎮  STEAM AGENT - Instalación Automática  🤖      ║"
echo "╚═══════════════════════════════════════════════════════════╝"
echo ""

GREEN='\033[0;32m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
NC='\033[0m'

print_success() { echo -e "${GREEN}✅ $1${NC}"; }
print_warning() { echo -e "${YELLOW}⚠️  $1${NC}"; }
print_error()   { echo -e "${RED}❌ $1${NC}"; }

echo "🔍 Verificando instalación de Python..."
if command -v python3 &> /dev/null; then
    PYTHON_VERSION=$(python3 --version | cut -d' ' -f2)
    print_success "Python $PYTHON_VERSION encontrado"
else
    print_error "Python 3.10+ no está instalado"
    exit 1
fi

echo ""
echo "📦 Configurando entorno virtual..."
if [ -d "venv" ]; then
    print_warning "El entorno virtual ya existe. ¿Deseas recrearlo? (s/n)"
    read -r response
    if [[ "$response" =~ ^([sS])$ ]]; then
        rm -rf venv
        python3 -m venv venv
        print_success "Entorno virtual recreado"
    else
        print_success "Usando entorno virtual existente"
    fi
else
    python3 -m venv venv
    print_success "Entorno virtual creado"
fi

source venv/bin/activate
print_success "Entorno virtual activado"

echo ""
echo "📥 Instalando dependencias..."
pip install -q --upgrade pip
pip install -q -r requirements.txt
print_success "Dependencias instaladas correctamente"

echo ""
echo "🔐 Configurando archivo .env..."
if [ -f ".env" ]; then
    print_warning "El archivo .env ya existe — se mantendrá intacto."
else
    cp .env.example .env
    print_success "Archivo .env creado desde .env.example"
fi

echo ""
echo "═══════════════════════════════════════════════════════════"
echo "🎯 SIGUIENTE PASO: Completa .env o inicia la app de escritorio:"
echo ""
echo "  source venv/bin/activate"
echo "  python -m src.ui.app    # App de Escritorio (Recomendado)"
echo "  python -m src.main      # Consola interactiva"
echo "  python -m src.voice     # Modo Voz Push-To-Talk"
echo "  python -m src.bot       # Bot de Discord"
echo "═══════════════════════════════════════════════════════════"
print_success "¡Instalación completada!"
