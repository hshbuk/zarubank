package il.filtered.store

import android.content.res.ColorStateList
import android.graphics.Color
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import android.widget.Button
import android.widget.ImageView
import android.widget.TextView
import androidx.recyclerview.widget.RecyclerView
import java.util.concurrent.ExecutorService

enum class InstallState { NOT_INSTALLED, UPDATE_AVAILABLE, INSTALLED }

class AppAdapter(
    private val iconExecutor: ExecutorService,
    private val getState: (StoreApp) -> InstallState,
    private val onCardClick: (StoreApp) -> Unit,
    private val onActionClick: (StoreApp, InstallState) -> Unit
) : RecyclerView.Adapter<AppAdapter.VH>() {

    private var items: List<StoreApp> = emptyList()

    fun submitList(list: List<StoreApp>) {
        items = list
        notifyDataSetChanged()
    }

    class VH(view: View) : RecyclerView.ViewHolder(view) {
        val icon: ImageView = view.findViewById(R.id.appIcon)
        val name: TextView = view.findViewById(R.id.appName)
        val summary: TextView = view.findViewById(R.id.appSummary)
        val meta: TextView = view.findViewById(R.id.appMeta)
        val actionBtn: Button = view.findViewById(R.id.actionBtn)
    }

    override fun onCreateViewHolder(parent: ViewGroup, viewType: Int): VH {
        val v = LayoutInflater.from(parent.context).inflate(R.layout.item_app, parent, false)
        return VH(v)
    }

    override fun getItemCount(): Int = items.size

    override fun onBindViewHolder(holder: VH, position: Int) {
        val app = items[position]
        holder.name.text = app.name
        holder.summary.text = app.summary.ifBlank { app.packageName }
        val mb = String.format("%.1f MB", app.sizeBytes / (1024.0 * 1024.0))
        holder.meta.text = "v${app.versionName} · $mb · ${app.categories.firstOrNull().orEmpty()}"

        val state = getState(app)
        when (state) {
            InstallState.NOT_INSTALLED -> {
                holder.actionBtn.text = "התקן"
                holder.actionBtn.backgroundTintList = ColorStateList.valueOf(Color.parseColor("#0284C7"))
            }
            InstallState.UPDATE_AVAILABLE -> {
                holder.actionBtn.text = "עדכן"
                holder.actionBtn.backgroundTintList = ColorStateList.valueOf(Color.parseColor("#16A34A"))
            }
            InstallState.INSTALLED -> {
                holder.actionBtn.text = "פתח"
                holder.actionBtn.backgroundTintList = ColorStateList.valueOf(Color.parseColor("#334155"))
            }
        }

        holder.itemView.setOnClickListener { onCardClick(app) }
        holder.actionBtn.setOnClickListener { onActionClick(app, state) }

        holder.icon.tag = app.iconFile
        holder.icon.setImageResource(R.drawable.ic_store_shield)
        if (app.iconFile.isNotBlank()) {
            iconExecutor.execute {
                val bmp = RepoClient.loadIcon(app.iconFile)
                if (bmp != null) {
                    holder.icon.post {
                        if (holder.icon.tag == app.iconFile) {
                            holder.icon.setImageBitmap(bmp)
                        }
                    }
                }
            }
        }
    }
}
