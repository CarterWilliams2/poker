import asyncio
import logging
import random
from contextlib import suppress
from pathlib import Path
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from starlette.websockets import WebSocketDisconnected
from server.cards import card_text
from server.engine import BOTS, Card, Deck, evaluate, hand_name
from server.human import HumanAgent, PlayerLeft, PlayGame, PlaySettings
from server.watch import WatchSettings, parse, pick_seed, play_match

# uvicorn's own log, so that a crash shows up in the terminal running the server.
logger = logging.getLogger("uvicorn.error")

# Where npm run build puts the web app.
WEB_DIST = Path(__file__).resolve().parents[1] / "web" / "dist"

# The web app's pages. They aren't files: each one loads index.html, and then web/src/Pages.tsx
# draws the page for that address.
PAGES = ["/", "/watch", "/play", "/dev/fixtures"]

# Shown at those addresses until the web app has been built.
NOT_BUILT_PAGE = """<!doctype html>
<title>Poker</title>
<h1>The web app hasn't been built yet</h1>
<p>In <code>ui/web</code>, run <code>npm ci</code> and then <code>npm run build</code>.
Then restart <code>python ui/play.py</code> and reload this page.</p>
"""

class WebApp(StaticFiles):
    """The built web app's files and pages."""

    async def get_response(self, path, scope):
        return await super().get_response("index.html" if f"/{path}" in PAGES else path, scope)

def showdown(hands: list[list[Card]], board: list[Card]):
    """Names the best hand each player makes with the board, like "Full House", using the engine's
    scores, and marks the winners. Hands that tie for the best all win."""
    scores = [evaluate(hand + board) for hand in hands]
    best = max(scores)
    return [{"cards": [card_text(card) for card in hand],
             "name": hand_name(score),
             "wins": score == best}
            for hand, score in zip(hands, scores)]

# What a browser hears when it sends a binary frame, since every message is JSON text.
NOT_TEXT = "send messages as JSON text, not binary"

# What a socket raises once the browser has gone. WebSocketDisconnect comes from the first receive
# or send to notice, and WebSocketDisconnected from any after that.
GONE = (WebSocketDisconnect, WebSocketDisconnected)

# The code a socket closes with when the server crashed, which is WebSocket's own for an internal
# error. web/src/api.ts has it too, to tell a crash from a server that has stopped.
CRASHED = 1011

async def receive_text(socket: WebSocket):
    """The next message from the browser, or None if it wasn't text. Raises WebSocketDisconnect
    once the browser has gone."""
    message = await socket.receive()
    if message["type"] == "websocket.disconnect":
        raise WebSocketDisconnect(message.get("code", 1000))
    return message.get("text")

async def read_start(socket: WebSocket, kind: type[WatchSettings | PlaySettings]):
    """Waits for a good start message of this kind, answering anything else with an error. One
    without a seed gets one here, so that if the match crashes, the log says how to replay it."""
    while True:
        text = await receive_text(socket)
        try:
            if text is None:
                raise ValueError(NOT_TEXT)
            settings = parse(kind, text)
            return settings.model_copy(update={"seed": pick_seed(settings)})
        except ValueError as error:
            await socket.send_json({"type": "error", "message": str(error)})

async def report_crash(socket: WebSocket, settings: WatchSettings | PlaySettings | None):
    """Logs the exception being handled, with the start message that led to it, and closes the
    socket. The browser hears only that the server crashed: what went wrong stays in the log,
    because it could give away cards that are face down."""
    logger.exception("Exception on %s after the start message %s", socket.url.path,
                     settings and settings.model_dump_json())
    with suppress(*GONE):
        await socket.close(CRASHED)

def sender(socket: WebSocket):
    """A function that sends text over the socket from another thread, and waits until it's gone.

    Matches play on their own thread, because the engine plays a whole hand at once. Waiting for
    each message to go out means a browser that falls behind holds the match up, and one that has
    left raises WebSocketDisconnect, which ends the match.
    """
    loop = asyncio.get_running_loop()

    def send(text: str):
        asyncio.run_coroutine_threadsafe(socket.send_text(text), loop).result()
    return send

async def pass_moves(socket: WebSocket, human: HumanAgent):
    """Hands each message from the browser to human, answering the ones it can't take with an
    error. Once the browser has gone, it tells human so, which ends the game."""
    try:
        while True:
            text = await receive_text(socket)
            problem = NOT_TEXT if text is None else human.receive(text)
            if problem is not None:
                await socket.send_json({"type": "error", "message": problem})
    except GONE:
        pass
    finally:
        human.leave()

def create_app(web_dist: Path = WEB_DIST):
    """Builds the server: the API, plus the web app from web_dist once it has been built."""
    app = FastAPI(title="Poker")

    @app.get("/api/deal")
    def deal(seed: int | None = None):
        """Deals two players two cards each and a five-card board from a freshly shuffled engine
        deck, then names each hand and says which one wins. The same seed always gives the same
        deal."""
        deck = Deck(random.Random(seed))
        deck.shuffle_deck()
        hands = [[deck.get_a_card(), deck.get_a_card()] for _ in range(2)]
        board = [deck.get_a_card() for _ in range(5)]
        return {"hands": showdown(hands, board), "board": [card_text(card) for card in board]}

    @app.get("/api/bots")
    def bots():
        """The engine's bots, in the order to offer them, each with the name a start message uses
        for it and what it does."""
        return [{"name": name, "description": bot.description} for name, bot in BOTS.items()]

    @app.websocket("/ws/watch")
    async def watch(socket: WebSocket):
        """Plays a match between bots and streams it. ui/PROTOCOL.md describes the messages."""
        await socket.accept()
        settings = None
        try:
            settings = await read_start(socket, WatchSettings)
            await asyncio.to_thread(play_match, settings, sender(socket))
            await socket.close()
        except (*GONE, asyncio.CancelledError):
            # The browser left, or the server is quitting while a browser has stopped reading.
            pass
        except Exception:
            await report_crash(socket, settings)

    @app.websocket("/ws/play")
    async def play(socket: WebSocket):
        """Seats you at a table with bots and plays your turns as the browser says.
        ui/PROTOCOL.md describes the messages."""
        await socket.accept()
        settings = None
        try:
            settings = await read_start(socket, PlaySettings)
            game = PlayGame(settings, sender(socket))
            # Moves come in here while the game plays on its own thread and waits for them.
            moves = asyncio.ensure_future(pass_moves(socket, game.human))
            try:
                await asyncio.to_thread(game.play)
            finally:
                # However the game ended, nothing is left waiting for a move. Cancelling moves
                # tells the game the browser has gone, unless it's cancelled before it starts.
                moves.cancel()
                game.human.leave()
                # Waits for moves to stop, so that anything unexpected it raised is raised here
                # rather than lost.
                with suppress(asyncio.CancelledError):
                    await moves
            await socket.close()
        except (*GONE, PlayerLeft, asyncio.CancelledError):
            # The browser left, or the server is quitting.
            pass
        except Exception:
            await report_crash(socket, settings)

    # The web app goes last: mounted at /, it would hide every route added after it.
    if (web_dist / "index.html").is_file():
        app.mount("/", WebApp(directory=web_dist, html=True), name="web")
    else:
        def not_built():
            return NOT_BUILT_PAGE

        for page in PAGES:
            app.add_api_route(page, not_built, response_class=HTMLResponse)
    return app

app = create_app()
