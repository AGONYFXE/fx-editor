"""Where the packaged app starts. The helper processes are the same program, so
they branch off here, before Qt is loaded."""
import multiprocessing
import sys

if __name__ == "__main__":
    multiprocessing.freeze_support()
    if sys.argv[1:2] == ["--rife-worker"]:
        from app.interpolation.worker import main as worker_main
        worker_main(sys.argv[2:])
    from app.main import main
    sys.exit(main())
