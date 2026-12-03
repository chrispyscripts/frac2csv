// FracView: approved records and linked apps, at /api/records?a=<action>
// (lib/records.js says what each action does). The sign-in cookie or a linked app's token,
// checked here: the middleware lets this through without a cookie only when a token is
// sent, or to link an app with a code.
import { handle } from '../lib/records.js';
import { blobStore } from '../lib/saved-sessions.js';

async function route(request) {
  try { return await handle(request, await blobStore(), process.env.SESSION_SECRET); }
  catch (e) {
    console.error('records', e);
    return new Response(JSON.stringify({ error: 'That could not be reached. Try again in a moment.' }),
      { status: 500, headers: { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' } });
  }
}
export const GET = route;
export const POST = route;
