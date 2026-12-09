import os
from functools import cached_property

from speech import RUNTIME


MODELS = RUNTIME / "cactus"


class CactusRuntime:
    @cached_property
    def sdk(self):
        library = MODELS / "libcactus.so"
        if not library.is_file():
            raise RuntimeError("Install the local Cactus ARM64 runtime on UNO Q first.")
        os.environ["CACTUS_LIB_PATH"] = str(library)
        os.environ["CACTUS_TELEMETRY"] = "0"
        os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
        os.environ["HF_HUB_OFFLINE"] = "1"
        import cactus

        cactus.set_threads(2)
        return cactus

    @cached_property
    def whistle(self):
        return self.sdk.Whistle(weights=MODELS / "whistle.cact")

    @cached_property
    def mirage(self):
        return self.sdk.Mirage(weights=MODELS / "mirage.cact")

    def agent(self, tools):
        return self.sdk.Cactus(tools=tools, weights=MODELS / "needle3.cact",
                               stateless=True, auto_date=False)
