from aiohttp import web
from .route import routes


async def web_server():
    web_app = web.Application(client_max_size=30000000)
    web_app.add_routes(routes)

    return web_app

#Repo Developed by @aakash1230 on Telegram
#Dm to create custom powerfull repos
#Dm to Develop good repos in cheap price
#Owner of @Anime_Warior
