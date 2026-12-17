@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ============================================================
echo   Publicar Atualizacao no GitHub - epson-ecotank-central-pro
echo ============================================================
echo.
git status -s
echo.
set /p MSG="Digite a mensagem do commit (Enter para usar data/hora): "
if "%MSG%"=="" set MSG=chore: atualizacao do projeto (%DATE% %TIME:~0,5%)
git add .
git commit -m "%MSG%"
if %ERRORLEVEL% NEQ 0 (
    echo Nenhuma alteracao nova para enviar ou commit cancelado.
    pause
    exit /b 0
)
git push origin main
echo.
echo Publicado com sucesso em: https://github.com/robsonrocharj/epson-ecotank-central-pro
pause
