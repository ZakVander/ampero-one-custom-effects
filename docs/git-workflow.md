# Flujo de trabajo con Git

Nota de referencia para este repo. Convención de ramas y comandos de uso
diario.

## Ramas

```
main                     versiones estables (probadas en la pedalera)
 └─ develop              integración
     ├─ feature/fw-analysis    análisis del firmware oficial
     ├─ feature/whammy-steps   (más adelante) Whammy por semitonos
     └─ feature/...            una rama por tarea
```

- Las ramas de trabajo salen de `develop` y se integran a `develop`.
- `develop` pasa a `main` solo cuando hay una versión probada.
- El remoto es `origin` (github.com/ZakVander/ampero-one-custom-effects),
  por el alias SSH `github-zak`.

## Listar lo hecho

```bash
git log --oneline --graph --all --decorate   # todo, con ramas
git log --oneline <rama>                      # solo una rama
git log --oneline develop..feature/fw-analysis  # lo que falta integrar a develop
git log --stat -3                             # últimos 3 commits con archivos
git show <hash>                               # contenido de un commit
git status                                    # estado del árbol de trabajo
git branch -vv                                # ramas locales y su upstream
```

## Trabajo diario en una feature

```bash
git switch feature/fw-analysis        # cambiar a la rama
# ...editar archivos...
git add <archivos>                    # o: git add -p  (por trozos)
git commit -m "tipo: descripción"
```

Prefijos de commit sugeridos: `docs:`, `feat:`, `fix:`, `refactor:`,
`tools:`, `chore:`.

## Crear una nueva feature

```bash
git switch develop
git switch -c feature/<nombre> develop
```

## Integrar una feature en develop

Antes del merge, actualizar la feature con lo último de develop:

```bash
git switch feature/<nombre>
git merge develop            # resolver conflictos si los hay
```

Luego integrar:

```bash
git switch develop
git merge --no-ff feature/<nombre>   # --no-ff conserva el commit de merge
```

## Publicar en el remoto

El push lo ejecuta el usuario (ver abajo). Comandos:

```bash
git push -u origin feature/<nombre>   # primera vez (fija upstream)
git push                              # siguientes veces
git push origin develop main          # subir varias ramas
```

## Reglas de este proyecto

- **El remoto lo modifica solo el usuario.** Claude puede hacer commits y
  merges locales, pero nunca `push`, `push --force`, borrar ramas remotas ni
  abrir PRs.
- Los binarios de Hotone (`firmware/original/`, `*.zip`, `*.bin`, `*.dxe`) y
  los temporales (`work/`) están en `.gitignore` y no se versionan.
- Atribución en los mensajes de commit: la que indique el entorno en cada
  momento.
