package il.filtered.store

import android.graphics.Bitmap
import android.graphics.BitmapFactory
import org.json.JSONObject
import java.io.File
import java.io.FileOutputStream
import java.net.HttpURLConnection
import java.net.URL
import java.security.MessageDigest
import java.util.concurrent.ConcurrentHashMap

data class StoreApp(
    val packageName: String,
    val name: String,
    val summary: String,
    val description: String,
    val categories: List<String>,
    val iconFile: String,
    val apkName: String,
    val versionName: String,
    val versionCode: Long,
    val sizeBytes: Long,
    val sha256: String
)

data class RepoIndex(
    val repoName: String,
    val repoDescription: String,
    val apps: List<StoreApp>
)

object RepoClient {
    // Hardcoded locked repository URL (cannot be modified at runtime)
    val LOCKED_BASE_URL: String = BuildConfig.LOCKED_REPO_URL.trimEnd('/')
    private val iconCache = ConcurrentHashMap<String, Bitmap>()

    fun fetchIndex(): RepoIndex {
        val url = URL("$LOCKED_BASE_URL/index-v1.json")
        val conn = (url.openConnection() as HttpURLConnection).apply {
            connectTimeout = 20_000
            readTimeout = 45_000
            setRequestProperty("User-Agent", "LockedFilteredStore/1.0")
        }
        val code = conn.responseCode
        if (code != 200) {
            throw RuntimeException("שגיאת שרת ($code) בטעינת רשימת האפליקציות")
        }
        val raw = conn.inputStream.bufferedReader(Charsets.UTF_8).use { it.readText() }
        val root = JSONObject(raw)
        val repoObj = root.optJSONObject("repo")
        val repoName = repoObj?.optString("name").orEmpty().ifBlank { "חנות מסוננת" }
        val repoDesc = repoObj?.optString("description").orEmpty()

        val pkgsObj = root.optJSONObject("packages") ?: JSONObject()
        val appsArr = root.optJSONArray("apps")
        val result = mutableListOf<StoreApp>()

        if (appsArr != null) {
            for (i in 0 until appsArr.length()) {
                val a = appsArr.getJSONObject(i)
                val pkg = a.optString("packageName")
                if (pkg.isBlank()) continue
                val pkgList = pkgsObj.optJSONArray(pkg) ?: continue
                if (pkgList.length() == 0) continue

                // Pick highest versionCode entry
                var best = pkgList.getJSONObject(0)
                for (j in 1 until pkgList.length()) {
                    val cand = pkgList.getJSONObject(j)
                    if (cand.optLong("versionCode") > best.optLong("versionCode")) {
                        best = cand
                    }
                }

                val cats = mutableListOf<String>()
                val catsArr = a.optJSONArray("categories")
                if (catsArr != null) {
                    for (c in 0 until catsArr.length()) {
                        cats.add(catsArr.getString(c))
                    }
                }
                if (cats.isEmpty()) cats.add("כללי")

                val loc = a.optJSONObject("localized")
                val prefLoc = loc?.optJSONObject("he")
                    ?: loc?.optJSONObject("iw")
                    ?: loc?.optJSONObject("en-US")

                val name = a.optString("name").ifBlank { prefLoc?.optString("name").orEmpty() }.ifBlank { pkg }
                val summary = a.optString("summary").ifBlank { prefLoc?.optString("summary").orEmpty() }
                val desc = a.optString("description").ifBlank { prefLoc?.optString("description").orEmpty() }

                result.add(
                    StoreApp(
                        packageName = pkg,
                        name = name,
                        summary = summary,
                        description = desc,
                        categories = cats,
                        iconFile = a.optString("icon"),
                        apkName = best.optString("apkName"),
                        versionName = best.optString("versionName"),
                        versionCode = best.optLong("versionCode"),
                        sizeBytes = best.optLong("size"),
                        sha256 = best.optString("hash")
                    )
                )
            }
        }

        result.sortBy { it.name.lowercase() }
        return RepoIndex(repoName, repoDesc, result)
    }

    fun loadIcon(iconFile: String): Bitmap? {
        if (iconFile.isBlank()) return null
        iconCache[iconFile]?.let { return it }
        return try {
            val conn = (URL("$LOCKED_BASE_URL/icons/$iconFile").openConnection() as HttpURLConnection).apply {
                connectTimeout = 10_000
                readTimeout = 15_000
            }
            if (conn.responseCode == 200) {
                val bmp = conn.inputStream.use { BitmapFactory.decodeStream(it) }
                if (bmp != null) iconCache[iconFile] = bmp
                bmp
            } else null
        } catch (_: Exception) {
            null
        }
    }

    fun downloadAndVerifyApk(
        app: StoreApp,
        destFile: File,
        onProgress: (Int) -> Unit
    ): File {
        destFile.parentFile?.mkdirs()
        val url = URL("$LOCKED_BASE_URL/${app.apkName}")
        val conn = (url.openConnection() as HttpURLConnection).apply {
            connectTimeout = 20_000
            readTimeout = 120_000
            setRequestProperty("User-Agent", "LockedFilteredStore/1.0")
        }
        if (conn.responseCode != 200) {
            throw RuntimeException("הורדת הקובץ נכשלה (${conn.responseCode})")
        }
        val total = if (conn.contentLengthLong > 0) conn.contentLengthLong else app.sizeBytes
        val digest = MessageDigest.getInstance("SHA-256")
        var downloaded = 0L

        conn.inputStream.use { input ->
            FileOutputStream(destFile).use { output ->
                val buf = ByteArray(32 * 1024)
                while (true) {
                    val read = input.read(buf)
                    if (read <= 0) break
                    output.write(buf, 0, read)
                    digest.update(buf, 0, read)
                    downloaded += read
                    if (total > 0) {
                        onProgress(((downloaded * 100) / total).toInt().coerceIn(0, 100))
                    }
                }
            }
        }

        // Verify SHA-256 against locked repo index
        if (app.sha256.isNotBlank()) {
            val actualHex = digest.digest().joinToString("") { "%02x".format(it) }
            if (!actualHex.equals(app.sha256, ignoreCase = true)) {
                destFile.delete()
                throw SecurityException("אימות SHA-256 נכשל! הקובץ נמחק מטעמי אבטחה.")
            }
        }
        return destFile
    }
}
