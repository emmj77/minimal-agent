package fr.ma.agent

import android.content.Context
import android.content.SharedPreferences
import android.util.Log
import org.json.JSONArray
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.io.File
import java.io.FileOutputStream
import java.io.IOException
import java.io.InputStream
import java.io.OutputStream
import java.net.HttpURLConnection
import java.net.URL
import java.net.URLEncoder
import java.nio.charset.StandardCharsets
import java.security.cert.Certificate
import java.security.cert.CertificateExpiredException
import java.security.cert.CertificateFactory
import java.security.cert.CertificateNotYetValidException
import java.security.cert.X509Certificate
import javax.net.ssl.HttpsURLConnection

/**
 * Le pont vu du téléphone, branché sur la V2 : une seule route, /api.
 *
 * GET /api rend l'état ; POST /api porte {gesture, args}. Le pont traduit cet état dans les
 * formes que l'écran lit déjà (skill, project, turn.running, agents, plan, pensée) : le layout
 * ne bouge pas, seule l'adresse et la forme des appels changent.
 *
 * Le certificat du poste reste épinglé quand l'adresse est en https.
 */
object Bridge {

  const val PREFS = "la"
  const val KEY_URL = "url"
  const val KEY_STATE = "state"
  const val KEY_FALLBACK = "fallback"
  const val KEY_BUBBLE = "bubble"

  // Adresse du poste dans le réseau Tailscale (fixe, traverse le NAT de l'opérateur).
  const val DEFAULT_URL = "http://100.66.81.33:8771"

  private const val TAG = "Jarvis"
  private const val CONNECT_MS = 6000
  private const val READ_MS = 180_000

  @Volatile private var pinned: Certificate? = null

  fun prefs(c: Context): SharedPreferences = c.getSharedPreferences(PREFS, Context.MODE_PRIVATE)

  fun normalize(raw: String): String {
    var u = raw.trim()
    if (u.isEmpty()) return DEFAULT_URL
    if (!u.startsWith("http://") && !u.startsWith("https://")) u = "http://$u"
    while (u.endsWith("/")) u = u.dropLast(1)
    return u
  }

  fun address(c: Context): String {
    val u = prefs(c).getString(KEY_URL, DEFAULT_URL) ?: DEFAULT_URL
    return normalize(u)
  }

  fun setAddress(c: Context, url: String) {
    prefs(c).edit().putString(KEY_URL, normalize(url)).apply()
  }

  fun fallbackEnabled(c: Context): Boolean = prefs(c).getBoolean(KEY_FALLBACK, false)

  fun setFallback(c: Context, on: Boolean) {
    prefs(c).edit().putBoolean(KEY_FALLBACK, on).apply()
  }

  /** La bulle flottante : allumée par défaut, un bouton de l'écran la coupe. */
  fun bubbleEnabled(c: Context): Boolean = prefs(c).getBoolean(KEY_BUBBLE, true)

  fun setBubble(c: Context, on: Boolean) {
    prefs(c).edit().putBoolean(KEY_BUBBLE, on).apply()
  }

  /** Le certificat épinglé, lu une fois. Absent ou illisible = toutes les connexions refusées. */
  fun cert(c: Context): Certificate? {
    pinned?.let { return it }
    return try {
      c.resources.openRawResource(R.raw.bridge_cert).use { input ->
        val x = CertificateFactory.getInstance("X.509").generateCertificate(input)
        pinned = x
        x
      }
    } catch (e: Exception) {
      Log.w(TAG, "certificat épinglé illisible : toutes les connexions seront refusées", e)
      null
    }
  }

  /** Une panne d'expiration se lit comme une panne réseau : on peut au moins la nommer. */
  fun certExpired(c: Context): Boolean {
    val x = cert(c)
    if (x !is X509Certificate) return false
    return try {
      x.checkValidity()
      false
    } catch (e: CertificateExpiredException) {
      true
    } catch (e: CertificateNotYetValidException) {
      Log.w(TAG, "certificat pas encore valide : horloge du téléphone en avance ?")
      false
    } catch (e: Exception) {
      false
    }
  }

  private fun open(c: Context, url: String): HttpURLConnection {
    val h = URL(url).openConnection() as HttpURLConnection
    if (h is HttpsURLConnection) {
      h.hostnameVerifier = javax.net.ssl.HostnameVerifier { _, session ->
        try {
          val chain = session.peerCertificates
          val expected = cert(c)
          chain.isNotEmpty() && expected != null && expected == chain[0]
        } catch (e: Exception) {
          false
        }
      }
    }
    h.connectTimeout = CONNECT_MS
    h.readTimeout = READ_MS
    val token = BuildConfig.DOOR_TOKEN
    if (token.isNotEmpty()) h.setRequestProperty("X-Token", token)
    return h
  }

  class Reply(val code: Int, val payload: String) {
    fun ok() = code < 400
  }

  /** Statut et corps restent séparés : un 500 portant du JSON n'est pas une réponse ordinaire. */
  private fun exchange(c: Context, base: String, route: String, body: ByteArray?, type: String?): Reply {
    val h = open(c, base + route)
    try {
      if (body == null) {
        h.requestMethod = "GET"
      } else {
        h.requestMethod = "POST"
        h.doOutput = true
        h.setRequestProperty("Content-Type", type ?: "application/octet-stream")
        h.setFixedLengthStreamingMode(body.size)
        h.outputStream.use { o: OutputStream ->
          o.write(body)
          o.flush()
        }
      }
      val code = h.responseCode
      val stream: InputStream? = if (code >= 400) h.errorStream else h.inputStream
      val text = if (stream == null) "" else String(readBytes(stream), StandardCharsets.UTF_8)
      return Reply(code, text)
    } finally {
      h.disconnect()
    }
  }

  /** L'état de la V2, tel qu'il sort de /api. */
  private fun rawState(c: Context): String {
    val r = exchange(c, address(c), "/api", null, null)
    if (!r.ok()) throw IOException("le poste a rendu ${r.code}")
    return r.payload
  }

  fun state(c: Context): JSONObject = asObject(rawState(c))

  /** thread(c): le fil du poste, chaque message avec sa timeline — la source, pas une copie */
  fun thread(c: Context): JSONArray = lite(c).optJSONArray("thread") ?: JSONArray()

  /** lite(c): le fil seulement — 7 Ko au lieu de 54, ce qu un telephone en relais peut porter */
  fun lite(c: Context): JSONObject {
    val r = exchange(c, address(c), "/api?lite=1", null, null)
    if (!r.ok()) throw IOException("le poste a rendu ${r.code}")
    return asObject(r.payload)
  }

  /** Un geste de la V2 : {gesture, args} vers la seule route. */
  fun api(c: Context, gesture: String, args: JSONObject): String {
    val body = JSONObject().put("gesture", gesture).put("args", args)
      .toString().toByteArray(StandardCharsets.UTF_8)
    val r = exchange(c, address(c), "/api", body, "application/json; charset=utf-8")
    if (!r.ok()) throw IOException("le poste a rendu ${r.code}")
    return r.payload
  }

  private fun sectionsHead(st: JSONObject): JSONArray =
    st.optJSONObject("head")?.optJSONArray("sections") ?: JSONArray()

  private fun bodyOf(label: String, st: JSONObject): String {
    val sections = sectionsHead(st)
    for (i in 0 until sections.length()) {
      val o = sections.optJSONObject(i) ?: continue
      if (o.optString("label") == label) return o.optString("body", "")
    }
    return ""
  }

  /** L'état traduit : les clés que l'écran lit déjà, remplies depuis la V2. */
  private fun legacy(st: JSONObject): JSONObject {
    val turn = JSONObject().put("running", st.optJSONObject("turn")?.optString("status") == "busy")
    val engine = st.optJSONObject("model") ?: JSONObject()
    val usage = st.optJSONObject("usage") ?: JSONObject()
    return JSONObject()
      .put("skill", bodyOf("THE ACTIVE SKILL", st).trim().ifEmpty { "—" })
      .put("project", bodyOf("THE ACTIVE PROJECT", st).trim().ifEmpty { "—" })
      .put("turn", turn)
      .put("model", JSONObject()
        .put("alias", engine.optString("alias"))
        .put("model", engine.optString("alias"))
        .put("provider", engine.optString("provider")))
      .put("usage", usage)
      .put("version", st.optString("version"))
      .put("agents", st.optJSONArray("agents") ?: JSONArray())
      .put("thinking", st.optJSONObject("thinking")?.optString("text") ?: "")
      .put("timeline", st.optJSONArray("timeline") ?: JSONArray())
  }

  fun get(c: Context, route: String): String {
    val st = state(c)
    return when {
      route.startsWith("/state") -> legacy(st).toString()

      route.startsWith("/agents") -> {
        val agents = st.optJSONArray("agents") ?: JSONArray()
        val main = st.optString("main")
        val rows = JSONArray()
        for (i in 0 until agents.length()) {
          val a = agents.optJSONObject(i) ?: continue
          val active = a.optBoolean("active")
          rows.put(
            JSONObject()
              .put("name", a.optString("name"))
              .put("main", a.optString("name") == main)
              .put("status", if (active) "travaille · pid " + a.opt("pid") else "au repos")
          )
        }
        val board = JSONArray()
        bodyOf("THE AGENTS", st).split("\n").forEach { if (it.isNotBlank()) board.put(it) }
        JSONObject().put("agents", rows).put("board", board).toString()
      }

      route.startsWith("/history") -> JSONObject().put("turns", JSONArray()).toString()
      route.startsWith("/skills") -> JSONObject().put("skills", st.optJSONArray("skills") ?: JSONArray()).toString()
      route.startsWith("/projects") -> JSONObject().put("projects", st.optJSONArray("projects") ?: JSONArray()).toString()
      route.startsWith("/toolmap") -> JSONObject().put("map", JSONObject()).toString()
      route.startsWith("/approval") -> JSONObject().put("pending", false).toString()
      route.startsWith("/plan") -> JSONObject().put("text", bodyOf("THE LOADED SKILL PLAN", st)).put("thinking", st.optJSONObject("thinking")?.optString("text") ?: "").toString()
      route.startsWith("/ping") -> JSONObject().put("ok", true).put("at", st.optString("at")).toString()

      route.startsWith("/engine") -> {
        val engines = st.optJSONArray("engines") ?: JSONArray()
        JSONObject().put("engines", engines).toString()
      }

      route.startsWith("/thinking") -> {
        val out = JSONArray()
        (st.optJSONObject("thinking")?.optString("text") ?: "").split("\n")
          .filter { it.isNotBlank() }.forEach { out.put(it) }
        out.toString()
      }

      route.startsWith("/journal") -> {
        val feed = st.optJSONObject("terminal")?.optJSONArray("feed") ?: JSONArray()
        val out = JSONArray()
        for (i in 0 until feed.length()) {
          val one = feed.optJSONObject(i) ?: continue
          out.put(one.optString("kind") + " · " + one.optString("text"))
        }
        out.toString()
      }

      else -> rawState(c)
    }
  }

  fun post(c: Context, route: String, body: ByteArray, type: String): String {
    val r = exchange(c, address(c), route, body, type)
    if (!r.ok()) throw IOException("le poste a rendu ${r.code}")
    return r.payload
  }

  /** Ce que l'humain dit au poste : un tour, par la route unique. */
  fun say(c: Context, text: String): String {
    val o = asObject(api(c, "user_say", JSONObject().put("text", text)))
    val ok = o.optBoolean("ok", true)
    val turn = o.optJSONObject("turn") ?: JSONObject()
    val said = o.optString("text")            // ce que l'utilisateur a écrit, renvoyé tel quel
    val answer = turn.optString("reply").ifBlank { turn.optString("said") }
    val audios = ArrayList<String>()
    o.optJSONObject("spoken")?.optString("name", "")?.let { if (it.isNotEmpty()) audios.add(it) }
    o.optString("audio", "").let { if (it.isNotEmpty()) audios.add(it) }
    return JSONObject()
      .put("text", said.ifBlank { answer })
      .put("response", answer)               // la bulle lit la réponse de l'agent
      .put("audios", JSONArray(audios))
      .put("ok", ok)
      .put("showError", if (ok && answer.isNotBlank()) "" else (said.ifBlank { "pas de réponse" }))
      .toString()
  }

  /** Un mot sur le chat des agents. */
  fun chat(c: Context, to: String, body: String): String =
    api(c, "chat_post", JSONObject().put("to", to).put("body", body))

  /** La voix entre par l'oreille du poste, et le texte revient : c'est lui qui ouvre le tour. */
  fun voice(c: Context, audio: ByteArray, mime: String): String {
    val heard = asObject(hear(c, audio, mime))
    val said = heard.optString("text")
    if (said.isBlank()) throw IOException("l'oreille n'a rien entendu")
    val o = asObject(say(c, said))
    return JSONObject()
      .put("heard", said)
      .put("request", said)           // le tour vocal lit « request »
      .put("text", o.optString("text"))
      .put("response", o.optString("text"))
      .toString()
  }

  fun image(c: Context, img: ByteArray, mime: String): String =
    throw IOException("l'image n'est pas branchée en V2")

  fun hear(c: Context, audio: ByteArray, mime: String): String {
    val raw = android.util.Base64.encodeToString(audio, android.util.Base64.NO_WRAP)
    val format = when {
      mime.contains("wav") -> "wav"
      mime.contains("ogg") -> "ogg"
      else -> "m4a"
    }
    val o = asObject(api(c, "voice_hear", JSONObject().put("wav", raw).put("format", format)))
    return JSONObject().put("text", o.optString("text")).put("ok", o.optBoolean("ok", false)).toString()
  }

  /** La bouche : le poste écrit le wav, l'app le joue depuis /audio/<nom>. */
  fun speak(c: Context, text: String): String {
    val o = asObject(api(c, "voice_say", JSONObject().put("text", text)))
    val inner = asObject(o.optString("text"))
    val path = inner.optString("audio")
    val name = path.substringAfterLast('/')
    return JSONObject().put("audio", name).put("said", inner.optString("said")).toString()
  }

  fun command(c: Context, line: String): String =
    JSONObject().put("ok", false).put("text", "les commandes du pont V1 ne sont pas reprises").toString()

  fun approval(c: Context): String = JSONObject().put("pending", false).toString()

  fun approve(c: Context): String = JSONObject().put("ok", false).put("text", "aucune approbation en attente").toString()

  fun deny(c: Context): String = JSONObject().put("ok", false).put("text", "aucune approbation en attente").toString()

  /** L'APK servie par le poste, telechargee dans le cache pour l'installeur systeme. */
  fun downloadApk(c: Context): File {
    val dir = File(c.cacheDir, "update").apply { mkdirs() }
    val dst = File(dir, "LA-app.apk")
    val h = open(c, address(c) + "/apk")
    try {
      if (h.responseCode >= 400) throw IOException("apk ${h.responseCode}")
      h.inputStream.use { input -> FileOutputStream(dst).use { o -> input.copyTo(o, 32 * 1024) } }
      return dst
    } finally {
      h.disconnect()
    }
  }

  fun take(c: Context, alias: String): String {
    val body = JSONObject().put("gesture", "engine_take").put("args", JSONObject().put("alias", alias))
    return post(c, "/api", body.toString().toByteArray(Charsets.UTF_8), "application/json")
  }

  class Engine(val alias: String, val model: String, val active: Boolean)

  fun engines(c: Context): List<Engine> {
    val out = ArrayList<Engine>()
    try {
      val j = get(c, "/engine").trim()
      val a: JSONArray? = if (j.startsWith("[")) JSONArray(j) else asObject(j).optJSONArray("engines")
      if (a == null) return out
      for (i in 0 until a.length()) {
        val o = a.optJSONObject(i) ?: continue
        out.add(Engine(o.optString("alias", ""), o.optString("model", ""), o.optBoolean("active", false)))
      }
    } catch (e: Exception) {
      Log.w(TAG, "les moteurs du poste sont illisibles", e)
    }
    return out
  }

  /** Les wav que la bouche a faits pour le dernier tour : l'app les joue depuis /audio/<nom>. */
  fun spoken(c: Context): List<String> {
    val out = ArrayList<String>()
    try {
      val one = state(c).optJSONObject("spoken") ?: return out
      val name = one.optString("name", "")
      if (name.isNotEmpty()) out.add(name)
    } catch (e: Exception) {
      Log.w("la", "spoken illisible", e)
    }
    return out
  }

  /** Le wav ne compte que s il est né après le début du tour : celui du tour d avant ne se rejoue pas. */
  fun spokenSince(c: Context, since: Double): List<String> {
    val out = ArrayList<String>()
    try {
      val one = state(c).optJSONObject("spoken") ?: return out
      val name = one.optString("name", "")
      val at = one.optDouble("at", 0.0)
      if (name.isNotEmpty() && at >= since - 1.0) out.add(name)
    } catch (e: Exception) {
      Log.w("la", "spoken illisible", e)
    }
    return out
  }

  fun lines(c: Context, route: String): List<String> {
    val out = ArrayList<String>()
    try {
      val st = state(c)
      when (route) {
        "/thinking" -> {
          val text = st.optJSONObject("thinking")?.optString("text") ?: ""
          if (text.isNotBlank()) text.split("\n\n").forEach { if (it.isNotBlank()) out.add(it.trim()) }
        }
        "/timeline" -> {
          val list = st.optJSONArray("timeline") ?: return out
          for (i in 0 until list.length()) {
            val one = list.optJSONObject(i) ?: continue
            out.add(one.toString())
          }
        }
        "/journal" -> {
          val list = st.optJSONArray("journal") ?: return out
          for (i in 0 until list.length()) out.add(list.optString(i, ""))
        }
      }
    } catch (e: Exception) {
      Log.w("la", "lines $route illisible", e)
    }
    return out
  }

  fun linesLegacy(c: Context, route: String): List<String> {
    val out = ArrayList<String>()
    try {
      val j = get(c, route).trim()
      val a = if (j.startsWith("[")) JSONArray(j) else JSONArray()
      for (i in 0 until a.length()) {
        val s = a.optString(i, "")
        if (s.isNotBlank()) out.add(s)
      }
    } catch (e: Exception) {
      Log.w(TAG, "$route illisible", e)
    }
    return out
  }

  fun stop(c: Context) {
    try {
      api(c, "user_say", JSONObject().put("text", "/stop"))
    } catch (e: Exception) {
      Log.w(TAG, "arrêt refusé", e)
    }
  }

  fun audioFile(c: Context, name: String): File {
    val h = open(c, address(c) + "/audio/" + URLEncoder.encode(name, "UTF-8"))
    try {
      if (h.responseCode >= 400) throw IOException("audio ${h.responseCode}")
      val f = File(c.cacheDir, "reply-${System.nanoTime()}.wav")
      h.inputStream.use { input ->
        FileOutputStream(f).use { o -> input.copyTo(o, 16 * 1024) }
      }
      return f
    } finally {
      h.disconnect()
    }
  }

  fun readBytes(input: InputStream): ByteArray {
    input.use { s ->
      ByteArrayOutputStream().use { b ->
        val buf = ByteArray(16 * 1024)
        while (true) {
          val n = s.read(buf)
          if (n == -1) break
          b.write(buf, 0, n)
        }
        return b.toByteArray()
      }
    }
  }

  /** Toute reponse devient un objet : un objet reste tel quel, une liste va sous items, un texte sous text. */
  fun asObject(json: String?): JSONObject {
    val t = (json ?: "").trim()
    if (t.isEmpty()) return JSONObject()
    return try {
      when {
        t.startsWith("{") -> JSONObject(t)
        t.startsWith("[") -> JSONObject().put("items", JSONArray(t))
        else -> JSONObject().put("text", t)
      }
    } catch (e: Exception) {
      JSONObject().put("text", t)
    }
  }

  /** Champ texte d'un objet JSON, "" s'il manque. */
  fun field(json: String?, key: String): String {
    if (json.isNullOrEmpty()) return ""
    return try {
      asObject(json).optString(key, "")
    } catch (e: Exception) {
      ""
    }
  }
}
