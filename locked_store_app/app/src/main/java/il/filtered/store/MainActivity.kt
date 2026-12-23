package il.filtered.store

import android.app.AlertDialog
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.provider.Settings
import android.text.Editable
import android.text.TextWatcher
import android.view.View
import android.widget.Button
import android.widget.EditText
import android.widget.ProgressBar
import android.widget.TextView
import android.widget.Toast
import androidx.appcompat.app.AppCompatActivity
import androidx.core.content.FileProvider
import androidx.recyclerview.widget.LinearLayoutManager
import androidx.recyclerview.widget.RecyclerView
import androidx.swiperefreshlayout.widget.SwipeRefreshLayout
import com.google.android.material.chip.Chip
import com.google.android.material.chip.ChipGroup
import java.io.File
import java.util.concurrent.Executors

class MainActivity : AppCompatActivity() {

    private val ioExecutor = Executors.newFixedThreadPool(4)
    private lateinit var storeTitle: TextView
    private lateinit var storeSubtitle: TextView
    private lateinit var searchInput: EditText
    private lateinit var categoryChips: ChipGroup
    private lateinit var statusText: TextView
    private lateinit var swipeRefresh: SwipeRefreshLayout
    private lateinit var adapter: AppAdapter

    private var allApps: List<StoreApp> = emptyList()
    private var selectedCategory: String = ""
    private var onlyUpdates: Boolean = false

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_main)

        storeTitle = findViewById(R.id.storeTitle)
        storeSubtitle = findViewById(R.id.storeSubtitle)
        searchInput = findViewById(R.id.searchInput)
        categoryChips = findViewById(R.id.categoryChips)
        statusText = findViewById(R.id.statusText)
        swipeRefresh = findViewById(R.id.swipeRefresh)
        val recycler: RecyclerView = findViewById(R.id.appsRecycler)

        adapter = AppAdapter(
            iconExecutor = ioExecutor,
            getState = { getInstallState(it) },
            onCardClick = { showAppDetails(it) },
            onActionClick = { app, state -> handleAction(app, state) }
        )
        recycler.layoutManager = LinearLayoutManager(this)
        recycler.adapter = adapter

        findViewById<Button>(R.id.refreshBtn).setOnClickListener { loadRepo() }
        swipeRefresh.setOnRefreshListener { loadRepo() }

        searchInput.addTextChangedListener(object : TextWatcher {
            override fun beforeTextChanged(s: CharSequence?, start: Int, count: Int, after: Int) {}
            override fun onTextChanged(s: CharSequence?, start: Int, before: Int, count: Int) { applyFilters() }
            override fun afterTextChanged(s: Editable?) {}
        })

        loadRepo()
    }

    override fun onResume() {
        super.onResume()
        if (allApps.isNotEmpty()) {
            rebuildCategoryChips()
            applyFilters()
        }
    }

    private fun getInstalledVersionCode(pkg: String): Long? {
        return try {
            val info = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                packageManager.getPackageInfo(pkg, PackageManager.PackageInfoFlags.of(0))
            } else {
                @Suppress("DEPRECATION")
                packageManager.getPackageInfo(pkg, 0)
            }
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) info.longVersionCode
            else @Suppress("DEPRECATION") info.versionCode.toLong()
        } catch (_: Exception) {
            null
        }
    }

    private fun getInstallState(app: StoreApp): InstallState {
        val installed = getInstalledVersionCode(app.packageName) ?: return InstallState.NOT_INSTALLED
        return if (app.versionCode > installed) InstallState.UPDATE_AVAILABLE else InstallState.INSTALLED
    }

    private fun loadRepo() {
        swipeRefresh.isRefreshing = true
        statusText.visibility = View.GONE
        ioExecutor.execute {
            try {
                val repo = RepoClient.fetchIndex()
                runOnUiThread {
                    swipeRefresh.isRefreshing = false
                    storeTitle.text = repo.repoName
                    storeSubtitle.text = "${repo.apps.size} אפליקציות מאושרות · חנות סגורה"
                    allApps = repo.apps
                    rebuildCategoryChips()
                    applyFilters()
                }
            } catch (e: Exception) {
                runOnUiThread {
                    swipeRefresh.isRefreshing = false
                    statusText.visibility = View.VISIBLE
                    statusText.text = "לא ניתן לטעון את החנות כרגע:\n${e.message}\nמשוך למטה כדי לנסות שוב."
                }
            }
        }
    }

    private fun rebuildCategoryChips() {
        categoryChips.removeAllViews()
        val updatesCount = allApps.count { getInstallState(it) == InstallState.UPDATE_AVAILABLE }

        fun addChip(label: String, isSelected: Boolean, onClick: () -> Unit) {
            val chip = Chip(this).apply {
                text = label
                isCheckable = true
                isChecked = isSelected
                setTextColor(0xFFF8FAFC.toInt())
                setChipBackgroundColorResource(android.R.color.transparent)
                setOnClickListener { onClick() }
            }
            categoryChips.addView(chip)
        }

        addChip("הכל (${allApps.size})", !onlyUpdates && selectedCategory.isEmpty()) {
            onlyUpdates = false
            selectedCategory = ""
            applyFilters()
        }

        if (updatesCount > 0) {
            addChip("עדכונים ($updatesCount)", onlyUpdates) {
                onlyUpdates = true
                selectedCategory = ""
                applyFilters()
            }
        }

        val preferred = listOf("מומלץ", "קודש ותורה", "תפילה וזמנים", "בסיס ומערכת", "תקשורת ואינטרנט", "ניווט ותחבורה", "מדיה", "כלים ומסמכים", "אבטחה")
        val present = allApps.flatMap { it.categories }.distinct()
        val ordered = preferred.filter { it in present } + present.filter { it !in preferred }

        for (cat in ordered) {
            addChip(cat, !onlyUpdates && selectedCategory == cat) {
                onlyUpdates = false
                selectedCategory = cat
                applyFilters()
            }
        }
    }

    private fun applyFilters() {
        val q = searchInput.text?.toString().orEmpty().trim().lowercase()
        val filtered = allApps.filter { app ->
            val matchUpdate = !onlyUpdates || getInstallState(app) == InstallState.UPDATE_AVAILABLE
            val matchCat = selectedCategory.isEmpty() || selectedCategory in app.categories
            val matchQ = q.isEmpty() ||
                app.name.lowercase().contains(q) ||
                app.summary.lowercase().contains(q) ||
                app.packageName.lowercase().contains(q)
            matchUpdate && matchCat && matchQ
        }
        adapter.submitList(filtered)
        if (filtered.isEmpty() && allApps.isNotEmpty()) {
            statusText.visibility = View.VISIBLE
            statusText.text = "לא נמצאו אפליקציות תואמות."
        } else if (allApps.isNotEmpty()) {
            statusText.visibility = View.GONE
        }
    }

    private fun showAppDetails(app: StoreApp) {
        val state = getInstallState(app)
        val mb = String.format("%.1f MB", app.sizeBytes / (1024.0 * 1024.0))
        val msg = buildString {
            if (app.summary.isNotBlank()) appendLine(app.summary).appendLine()
            if (app.description.isNotBlank() && app.description != app.summary) {
                appendLine(app.description).appendLine()
            }
            appendLine("גרסה: ${app.versionName}")
            appendLine("גודל: $mb")
            append("מזהה: ${app.packageName}")
        }

        val primaryLabel = when (state) {
            InstallState.NOT_INSTALLED -> "התקן"
            InstallState.UPDATE_AVAILABLE -> "עדכן"
            InstallState.INSTALLED -> "פתח"
        }

        val builder = AlertDialog.Builder(this)
            .setTitle(app.name)
            .setMessage(msg)
            .setPositiveButton(primaryLabel) { _, _ -> handleAction(app, state) }
            .setNegativeButton("סגור", null)

        if (state != InstallState.NOT_INSTALLED) {
            builder.setNeutralButton("הסר") { _, _ ->
                val intent = Intent(Intent.ACTION_DELETE, Uri.parse("package:${app.packageName}"))
                startActivity(intent)
            }
        }
        builder.show()
    }

    private fun handleAction(app: StoreApp, state: InstallState) {
        if (state == InstallState.INSTALLED) {
            val launch = packageManager.getLaunchIntentForPackage(app.packageName)
            if (launch != null) startActivity(launch)
            else Toast.makeText(this, "לאפליקציה זו אין מסך פתיחה ישיר", Toast.LENGTH_SHORT).show()
            return
        }

        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O && !packageManager.canRequestPackageInstalls()) {
            AlertDialog.Builder(this)
                .setTitle("נדרשת הרשאת התקנה")
                .setMessage("כדי להתקין אפליקציות מהחנות המסוננת, יש לאשר פעם אחת 'התקן אפליקציות ממקור זה'.")
                .setPositiveButton("פתח הגדרות") { _, _ ->
                    val intent = Intent(
                        Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
                        Uri.parse("package:$packageName")
                    )
                    startActivity(intent)
                }
                .setNegativeButton("ביטול", null)
                .show()
            return
        }

        downloadAndInstall(app)
    }

    private fun downloadAndInstall(app: StoreApp) {
        val bar = ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal).apply {
            max = 100
            progress = 0
            setPadding(48, 32, 48, 16)
        }
        val dlg = AlertDialog.Builder(this)
            .setTitle("מוריד את ${app.name}...")
            .setMessage("מאמת חתימת SHA-256 לפני ההתקנה")
            .setView(bar)
            .setCancelable(false)
            .show()

        ioExecutor.execute {
            try {
                val apkFile = File(File(cacheDir, "apks"), "${app.packageName}_${app.versionCode}.apk")
                RepoClient.downloadAndVerifyApk(app, apkFile) { pct ->
                    runOnUiThread { bar.progress = pct }
                }
                runOnUiThread {
                    dlg.dismiss()
                    launchInstaller(apkFile)
                }
            } catch (e: Exception) {
                runOnUiThread {
                    dlg.dismiss()
                    Toast.makeText(this, "שגיאה: ${e.message}", Toast.LENGTH_LONG).show()
                }
            }
        }
    }

    private fun launchInstaller(apkFile: File) {
        val uri = FileProvider.getUriForFile(this, "${BuildConfig.APPLICATION_ID}.fileprovider", apkFile)
        val intent = Intent(Intent.ACTION_VIEW).apply {
            setDataAndType(uri, "application/vnd.android.package-archive")
            addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
            addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        }
        startActivity(intent)
    }
}
