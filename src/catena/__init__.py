"""
catena: language-agnostic DAGs of Slurm jobs, submitted through slurmrestd,
with data handed between tasks by Lux.
"""
__version__ = "0.1.0"

from .jobs.slurm import SlurmJob
from .lib.yaml_loader import Loader, safe_loader
from .models import JobManifest, SlurmSubmit, SlurmModel
import catena.lib.env as env
from .jobs import Manifest, Jobs
from .jobs.factory import TaskDAG

__all__ = ["__version__", "SlurmJob", "Manifest", "Jobs", "TaskDAG",
           "JobManifest", "SlurmSubmit", "SlurmModel"]
