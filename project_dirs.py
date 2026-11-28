# project_dirs.py
# Where a project keeps its files (CPU backend / FLAVE for Mac only; the
# original layout is unchanged elsewhere). A new project gets its own folder
#   <chosen folder>/<Name>/            PROJECT_HOME
#       <Name>.db                      the project (its _Undo / _AudioTmp /
#                                      preview temp files sit beside it)
#       render/                        default output of every render
# Media stays where it was imported from; it is referenced, not copied.
# Existing projects keep their folder as PROJECT_HOME, and get a render/
# folder the first time something is rendered.
#
# <chosen folder> is the projects root: ~/Documents/FLAVE Projects, made the
# first time it is needed, unless Global Settings names another folder
# (setting projects_root). File > New Project asks only for a name. ASCII only.

import os

RENDER_DIR = "render"
ROOT_NAME = "FLAVE Projects"
SETTING_ROOT = "projects_root"


def enabled():
    from cpu_compositor import use_cpu_backend
    return use_cpu_backend()


def default_root():
    # ~/Documents/FLAVE Projects
    return os.path.join(os.path.expanduser("~"), "Documents", ROOT_NAME)


def projects_root():
    # The folder new projects are created in: the Global Settings value when
    # there is one, else the default. Not created here (see ensure_root).
    try:
        from global_settings import _get_global_setting
        custom = (_get_global_setting(SETTING_ROOT, "") or "").strip()
    except Exception:
        custom = ""
    if custom:
        return os.path.abspath(os.path.expanduser(custom))
    return default_root()


def ensure_root():
    # projects_root(), created if it is missing (raises OSError on failure)
    root = projects_root()
    os.makedirs(root, exist_ok=True)
    return root


def tilde(path):
    # path with the home folder written as ~ (for messages)
    home = os.path.expanduser("~")
    if path == home or path.startswith(home + os.sep):
        return "~" + path[len(home):]
    return path


def project_home(project_db):
    # The folder that holds the project file
    return os.path.dirname(os.path.abspath(project_db)) if project_db else ""


def render_dir(project_db):
    # Default render folder: PROJECT_HOME/render (CPU backend), else the
    # project folder as in the original
    home = project_home(project_db)
    if home and enabled():
        return os.path.join(home, RENDER_DIR)
    return home


def new_project_paths(folder, name):
    # (project home, project db path) for a new project called name inside
    # folder; the home folder is named after the project
    import new_project
    db_name = os.path.basename(new_project.project_path_for("", name))
    stem = db_name[:-len(new_project.PROJECT_EXT)]
    if not enabled():
        return folder, os.path.join(folder, db_name)
    home = os.path.join(folder, stem)
    return home, os.path.join(home, db_name)


def make_home(home):
    # Create PROJECT_HOME and its render/ folder (raises OSError on failure)
    os.makedirs(os.path.join(home, RENDER_DIR), exist_ok=True)


def ensure_output_dir(out_path, project_db):
    # Create the folder of a render output when it is the project's own
    # render/ folder (any other missing folder is still an error)
    d = os.path.dirname(out_path)
    if d and not os.path.isdir(d) and os.path.normpath(d) == os.path.normpath(
            render_dir(project_db)):
        try:
            os.makedirs(d, exist_ok=True)
        except OSError:
            pass
