"""Start: python -m koppeling  (in de add-on via run.sh; op de pc met KOPPELING_OPTIES=<pad naar opties.json>).

In HA draait naast de koppeling ook de chat (menu-item Assistent, ontwerp §12) op poort 8099 achter de ingress.
Op de pc alleen als KOPPELING_CHAT_POORT gezet is (zo botsen twee test-add-ons niet op dezelfde poort).
"""
import asyncio
import logging
import os
import sys

from .ai_doorgever import AiDoorgever
from .chat import ChatServer
from .instellingen import OptieFout, laad
from .verbinding import Koppeling


async def _alles(inst) -> None:
    k = Koppeling(inst)
    taken = [k.draai()]
    poort = os.environ.get("KOPPELING_CHAT_POORT")
    if not inst.op_pc or poort:
        taken.append(ChatServer(k, inst.op_pc, int(poort or 8099)).draai())
    if not inst.op_pc or os.environ.get("KOPPELING_AI_POORT"):  # 0.4.73: AI voor de apps, via het portaal
        taken.append(AiDoorgever(k).draai())
    await asyncio.gather(*taken)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", datefmt="%H:%M:%S",
                        stream=sys.stdout)
    logging.getLogger("websockets").setLevel(logging.WARNING)
    try:
        inst = laad()
    except (OptieFout, OSError, ValueError, KeyError) as e:
        logging.error("opties kloppen niet: %s", e)
        sys.exit(1)
    try:
        asyncio.run(_alles(inst))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
