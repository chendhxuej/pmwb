<template>
  <div class="meeting-view">
    <PageHeader
      title="会议日程"
      subtitle="会议信息聚合与行动项联动"
    >
      <template #actions>
        <el-input
          v-model="keyword"
          placeholder="搜索会议 / 参会人"
          clearable
          class="head-search"
        >
          <template #prefix>
            <span class="search-ico">🔍</span>
          </template>
        </el-input>
        <el-button @click="typeMgrVisible = true">类型管理</el-button>
        <el-button type="primary" @click="handleAdd">＋ 新增会议</el-button>
      </template>
    </PageHeader>

    <!-- 本周概览 KPI 卡片 -->
    <div class="bento-grid kpi-strip">
      <div class="card kpi-card">
        <div class="kpi-num blue">{{ weekCount }}</div>
        <div class="kpi-label">本周会议</div>
      </div>
      <div class="card kpi-card">
        <div class="kpi-num amber">{{ plannedCount }}</div>
        <div class="kpi-label">待开会议</div>
      </div>
      <div class="card kpi-card">
        <div class="kpi-num green">{{ mineCount }}</div>
        <div class="kpi-label">我参与</div>
      </div>
      <div class="card kpi-card">
        <div class="kpi-num">{{ noteCount }}</div>
        <div class="kpi-label">已生成纪要</div>
      </div>
    </div>

    <!-- 视图切换 -->
    <div class="view-bar">
      <div class="view-tabs">
        <button
          v-for="v in viewDefs"
          :key="v.key"
          :class="['view-tab', { active: activeView === v.key }]"
          @click="activeView = v.key"
        >
          {{ v.label }}
        </button>
      </div>
      <div class="view-hint">
        当前共 <b>{{ filteredMeetings.length }}</b> 场会议
      </div>
    </div>

    <!-- ===== 月历视图 ===== -->
    <div v-show="activeView === 'cal'" class="bento-grid">
      <div class="card cal-card">
        <div class="card-header">
          <div>
            <div class="card-title">{{ calTitle }}</div>
            <div class="card-sub">点击日期查看当日会议安排</div>
          </div>
          <div class="cal-nav">
            <button class="pm-btn btn-sm" @click="prevMonth">‹ 上月</button>
            <button class="pm-btn btn-sm" @click="goToday">今天</button>
            <button class="pm-btn btn-sm" @click="nextMonth">下月 ›</button>
          </div>
        </div>
        <div class="cal-grid">
          <div v-for="d in dowLabels" :key="d" class="cal-dow">{{ d }}</div>
          <div
            v-for="cell in calendarDays"
            :key="cell.key"
            :class="['cal-cell', { other: !cell.inMonth, today: cell.isToday, selected: cell.key === selectedDateKey }]"
            @click="onCellClick(cell)"
          >
            <div class="cal-day">{{ cell.dayNum }}</div>
            <div class="cal-dots">
              <span
                v-for="m in cell.dayMeetings"
                :key="m.id"
                :class="['cal-dot', typeDotClass(m.meeting_type)]"
                :title="m.title"
              ></span>
            </div>
            <div v-if="cell.dayMeetings.length" class="cal-meta">
              {{ cell.dayMeetings.length }} 场会议
            </div>
          </div>
        </div>
      </div>

      <div class="card today-card">
        <div class="card-header">
          <div class="card-title">{{ selectedDateLabel }}</div>
          <button v-if="selectedDateKey !== todayKey" class="pm-btn btn-sm" @click="goTodaySelection">回到今天</button>
        </div>
        <div class="card-body today-list">
          <div
            v-for="m in selectedMeetings"
            :key="m.id"
            class="mt-row"
            @click="openDetail(m.id)"
          >
            <div class="mt-time">
              <div class="mt-hour">
                <template v-if="isMultiDay(m)">
                  {{ formatDateMD(m.start_time) }} {{ formatTime(m.start_time) }}
                </template>
                <template v-else>{{ formatTime(m.start_time) }}</template>
              </div>
              <div class="mt-dur">{{ durationText(m) }}</div>
            </div>
            <div class="mt-line" :class="lineCls(m.status)"></div>
            <div class="mt-body">
              <div class="mt-title">{{ m.title }}</div>
              <div class="mt-info"><span>📍 {{ m.location || '—' }}</span></div>
              <span v-if="isMultiDay(m)" class="mt-tag multi">
                跨天 {{ formatDateMD(m.start_time) }} ~ {{ formatDateMD(m.end_time) }}
              </span>
              <span class="mt-tag" :class="typeTagCls(m.meeting_type)">{{
                typeText(m.meeting_type)
              }}</span>
              <div class="mt-actions" @click.stop>
                <el-dropdown trigger="click" @command="(s) => changeMeetingStatus(m, s)">
                  <button
                    class="mt-act mt-act-status"
                    :class="'is-' + m.status"
                    :title="`当前状态：${statusLabel(m.status)}，点击更改`"
                  >
                    {{ statusLabel(m.status) }} ▾
                  </button>
                  <template #dropdown>
                    <el-dropdown-menu>
                      <el-dropdown-item
                        v-for="s in statusOptions"
                        :key="s.value"
                        :command="s.value"
                        :disabled="s.value === m.status"
                      >{{ s.label }}</el-dropdown-item>
                    </el-dropdown-menu>
                  </template>
                </el-dropdown>
                <button class="mt-act" title="发送会议通知邮件" @click="openMailDialog('notice', m)">✉ 通知</button>
                <button class="mt-act" title="发送会议纪要邮件" @click="openMailDialog('minutes', m)">✉ 纪要</button>
              </div>
            </div>
          </div>
          <div v-if="!selectedMeetings.length" class="empty-hint">
            {{ selectedDateKey === todayKey ? '今日暂无会议安排' : '该日暂无会议安排' }}
          </div>
        </div>
      </div>

      <div class="card up-card">
        <div class="card-header">
          <div class="card-title">待开会议</div>
        </div>
        <div class="card-body up-list">
          <div v-for="m in upcomingMeetings" :key="m.id" class="up-item" @click="openDetail(m.id)">
            <b class="up-date">{{ formatDateMD(m.start_time) }}</b>
            {{ m.title }} · {{ formatTime(m.start_time) }}
          </div>
          <div v-if="!upcomingMeetings.length" class="empty-hint">暂无待开会议</div>
          <div class="up-tip">点击右上「新增会议」发起安排</div>
        </div>
      </div>

      <div class="card sediment-card">
        <div class="card-header">
          <div class="card-title">待归档纪要</div>
          <span class="card-badge" v-if="pendingSedimentMeetings.length">{{ pendingSedimentMeetings.length }}</span>
        </div>
        <div class="card-body sediment-list">
          <div
            v-for="m in pendingSedimentMeetings"
            :key="m.id"
            class="sed-item"
            @click="openDetail(m.id)"
          >
            <div class="sed-title">{{ m.title }}</div>
            <div class="sed-meta">
              <span>{{ formatDateMD(m.start_time) }}</span>
              <span class="sed-flag">已召开·待归档</span>
            </div>
            <div class="sed-actions">
              <el-button size="small" text type="info" @click.stop="markNoMinutes(m)">无需纪要</el-button>
            </div>
          </div>
          <div v-if="!pendingSedimentMeetings.length" class="empty-hint">暂无待归档会议</div>
          <div class="up-tip">已召开未生成 Obsidian 纪要的会议</div>
        </div>
      </div>

      <div class="card month-card">
        <div class="card-header">
          <div class="card-title">{{ currentDate.getMonth() + 1 }} 月概览</div>
        </div>
        <div class="card-body month-stats">
          <div class="mini-stat">
            <div class="mini-num" style="color: var(--accent)">{{ monthCount }}</div>
            <div class="mini-lab">本月会议</div>
          </div>
          <div class="mini-stat">
            <div class="mini-num" style="color: var(--success)">{{ monthMine }}</div>
            <div class="mini-lab">我参与</div>
          </div>
          <div class="mini-stat">
            <div class="mini-num" style="color: var(--warning)">{{ monthNote }}</div>
            <div class="mini-lab">已生成纪要</div>
          </div>
        </div>
      </div>
    </div>

    <!-- ===== 会议列表视图 ===== -->
    <div v-show="activeView === 'list'" class="bento-grid">
      <div class="card span-12">
        <div class="card-header list-head">
          <div class="card-title">全部会议</div>
          <div class="list-filters">
            <el-select v-model="filterType" placeholder="全部类型" clearable style="width: 140px">
              <el-option
                v-for="t in meetingTypeOptions"
                :key="t.name"
                :label="t.name"
                :value="t.name"
              />
            </el-select>
            <el-select v-model="filterStatus" placeholder="全部状态" clearable style="width: 130px">
              <el-option
                v-for="s in statusOptions"
                :key="s.value"
                :label="s.label"
                :value="s.value"
              />
            </el-select>
          </div>
        </div>
        <el-table ref="pmTbl1"
          :data="pagedListMeetings"
          v-loading="loading"
          @row-click="(row) => openDetail(row.id)"
        >
          <el-table-column label="日期" width="100">
            <template #default="{ row }">{{ formatDateMD(row.start_time) }}</template>
          </el-table-column>
          <el-table-column label="时间" width="90">
            <template #default="{ row }">
              <span class="font-mono">{{ formatTime(row.start_time) }}</span>
            </template>
          </el-table-column>
          <el-table-column prop="title" label="会议主题" min-width="180" show-overflow-tooltip />
          <el-table-column label="类型" width="120">
            <template #default="{ row }">
              <span class="pm-tag" :class="typeTagCls(row.meeting_type)">{{
                typeText(row.meeting_type)
              }}</span>
            </template>
          </el-table-column>
          <el-table-column prop="host" label="组织者" width="100" />
          <el-table-column prop="convener" label="召集人" width="100" />
          <el-table-column prop="location" label="地点" min-width="140" show-overflow-tooltip />
          <el-table-column label="参会人" width="80">
            <template #default="{ row }">{{ (row.attendees || []).length }} 人</template>
          </el-table-column>
          <el-table-column label="状态" width="110">
            <template #default="{ row }">
              <span class="pm-tag" :class="statusMetaOf(row.status).cls">{{
                statusMetaOf(row.status).label
              }}</span>
            </template>
          </el-table-column>
          <el-table-column label="操作" width="180" fixed="right">
            <template #default="{ row }">
              <el-button link type="primary" @click.stop="openDetail(row.id)">详情</el-button>
              <el-button link type="primary" @click.stop="handleEdit(row)">编辑</el-button>
              <el-button link type="danger" @click.stop="handleDelete(row)">删除</el-button>
            </template>
          </el-table-column>
        </el-table>
        <el-pagination
          v-if="listMeetings.length > listPageSize"
          v-model:current-page="listPage"
          v-model:page-size="listPageSize"
          :total="listMeetings.length"
          :page-sizes="[10, 20, 50, 100]"
          layout="total, sizes, prev, pager, next"
          class="mt-pagination"
          @size-change="() => (listPage = 1)"
        />
      </div>
    </div>

    <!-- ===== 我的会议视图 ===== -->
    <div v-show="activeView === 'mine'" class="bento-grid">
      <div class="card span-12">
        <div class="card-header">
          <div>
            <div class="card-title">我参与的会议</div>
            <div class="card-sub">{{ currentUser }} 作为组织者或参会人</div>
          </div>
        </div>
        <el-table ref="pmTbl2"
          :data="pagedMineMeetings"
          v-loading="loading"
          @row-click="(row) => openDetail(row.id)"
        >
          <el-table-column label="日期" width="100">
            <template #default="{ row }">{{ formatDateMD(row.start_time) }}</template>
          </el-table-column>
          <el-table-column label="时间" width="90">
            <template #default="{ row }">
              <span class="font-mono">{{ formatTime(row.start_time) }}</span>
            </template>
          </el-table-column>
          <el-table-column prop="title" label="会议主题" min-width="180" show-overflow-tooltip />
          <el-table-column prop="convener" label="召集人" width="100" />
          <el-table-column prop="location" label="地点" min-width="140" show-overflow-tooltip />
          <el-table-column label="类型" width="120">
            <template #default="{ row }">
              <span class="pm-tag" :class="typeTagCls(row.meeting_type)">{{
                typeText(row.meeting_type)
              }}</span>
            </template>
          </el-table-column>
          <el-table-column label="状态" width="110">
            <template #default="{ row }">
              <span class="pm-tag" :class="statusMetaOf(row.status).cls">{{
                statusMetaOf(row.status).label
              }}</span>
            </template>
          </el-table-column>
          <el-table-column label="操作" width="160" fixed="right">
            <template #default="{ row }">
              <el-button link type="primary" @click.stop="openDetail(row.id)">详情</el-button>
              <el-button link type="primary" @click.stop="handleEdit(row)">编辑</el-button>
            </template>
          </el-table-column>
        </el-table>
        <el-pagination
          v-if="mineMeetings.length > minePageSize"
          v-model:current-page="minePage"
          v-model:page-size="minePageSize"
          :total="mineMeetings.length"
          :page-sizes="[10, 20, 50, 100]"
          layout="total, sizes, prev, pager, next"
          class="mt-pagination"
          @size-change="() => (minePage = 1)"
        />
      </div>
    </div>

    <!-- 会议详情抽屉（完整纪要编辑器） -->
    <el-drawer
      v-model="detailVisible"
      :title="detailMeeting?.title || '会议详情'"
      size="70%"
      direction="rtl"
    >
      <div v-loading="detailLoading" class="dw-body" v-if="detailMeeting">
        <!-- 1. 基础信息 -->
        <div class="dw-section">
          <div class="pm-section-title">
            基础信息
            <el-button link type="primary" class="sec-act" @click="editFromDetail">编辑</el-button>
          </div>
          <div class="info-grid">
            <div class="info-item">
              <span class="info-k">时间</span>
              <span class="info-v">{{ formatDateTime(detailMeeting.start_time) }} ·
                {{ durationText(detailMeeting) }}</span>
            </div>
            <div class="info-item">
              <span class="info-k">地点</span>
              <span class="info-v">{{ detailMeeting.location || '—' }}</span>
            </div>
            <div class="info-item">
              <span class="info-k">类型</span>
              <span class="info-v">{{ typeText(detailMeeting.meeting_type) }}</span>
            </div>
            <div class="info-item">
              <span class="info-k">状态</span>
              <span class="info-v">
                <span class="pm-tag" :class="statusMetaOf(detailMeeting.status).cls">{{
                  statusMetaOf(detailMeeting.status).label
                }}</span>
              </span>
            </div>
            <div class="info-item">
              <span class="info-k">组织者</span>
              <span class="info-v">{{ detailMeeting.host || '—' }}</span>
            </div>
            <div class="info-item">
              <span class="info-k">召集人</span>
              <span class="info-v">{{ detailMeeting.convener || '—' }}</span>
            </div>
            <div class="info-item">
              <span class="info-k">记录人</span>
              <span class="info-v">{{ detailMeeting.recorder || '—' }}</span>
            </div>
            <div class="info-item info-span2">
              <span class="info-k">参会人</span>
              <span class="info-v">{{ (detailMeeting.attendees || []).map(a => a.name).join('、') || '—' }}</span>
            </div>
            <div class="info-item info-span2" v-if="detailMeeting.attendee_notes">
              <span class="info-k">参会注意点</span>
              <span class="info-v note-text">{{ detailMeeting.attendee_notes }}</span>
            </div>
            <div class="info-item info-span2" v-if="detailMeeting.absentees">
              <span class="info-k">缺席人/请假</span>
              <span class="info-v note-text">{{ detailMeeting.absentees }}</span>
            </div>
          </div>
        </div>

        <!-- 2. 会议议题 -->
        <div class="dw-section">
          <div class="pm-section-title">
            会议议题
            <span class="sec-sub">（议题 / 商讨结论）</span>
            <el-button link type="primary" class="sec-act" @click="addAgenda">＋ 添加议题</el-button>
          </div>
          <div v-if="!(detailMeeting.agendas || []).length" class="empty-hint">暂无议题，点击右上添加</div>
          <div v-for="(ag, i) in detailMeeting.agendas" :key="i" class="ag-card">
            <div class="ag-head">
              <span class="ag-idx">议题 {{ i + 1 }}</span>
              <el-button link type="danger" @click="removeAgenda(i)">移除</el-button>
            </div>
            <el-input v-model="ag.topic" placeholder="议题标题" class="ag-input" />
            <label class="ag-label">议题背景说明</label>
            <el-input v-model="ag.background" type="textarea" :rows="2" placeholder="本议题的背景情况（可选）" class="ag-input" />
            <label class="ag-label">商讨结论</label>
            <el-input v-model="ag.conclusion" type="textarea" :rows="4" placeholder="本议题的结论/决议" />
          </div>
        </div>

        <!-- 3. 待办事项 -->
        <div class="dw-section">
          <div class="pm-section-title">
            待办事项
            <span class="sec-sub">（指定分类 / 模板 → 创建待办任务跟踪）</span>
            <el-button link type="primary" class="sec-act" @click="addAction">＋ 添加待办</el-button>
          </div>
          <div v-if="!(detailMeeting.actions || []).length" class="empty-hint">暂无待办事项</div>
          <div v-for="(act, i) in detailMeeting.actions" :key="i" class="act-card">
            <div class="act-head">
              <span class="act-idx">待办 {{ i + 1 }}</span>
              <div class="act-head-ops">
                <el-select v-model="act.status" placeholder="状态" size="small" style="width: 110px">
                  <el-option
                    v-for="s in actionStatusOptions"
                    :key="s.value"
                    :label="s.label"
                    :value="s.value"
                  />
                </el-select>
                <el-button link type="danger" size="small" @click="removeAction(i)">移除</el-button>
              </div>
            </div>
            <el-input v-model="act.content" type="textarea" :rows="2" placeholder="待办事项内容" class="act-input" />
            <div class="act-grid">
              <div>
                <label class="ag-label">负责人</label>
                <StaffSelect v-model="act.owner" multiple placeholder="可多选负责人" />
              </div>
              <div>
                <label class="ag-label">截止日期</label>
                <el-date-picker v-model="act.due_date" type="date" value-format="YYYY-MM-DD" placeholder="截止" style="width:100%" />
              </div>
            </div>
            <div class="act-grid">
              <div>
                <label class="ag-label">待办分类</label>
                <el-select v-model="act.category" placeholder="选择分类" clearable style="width:100%">
                  <el-option v-for="c in actionCategoryOptions" :key="c.value" :label="c.label" :value="c.value" />
                </el-select>
              </div>
              <div>
                <label class="ag-label">待办模板</label>
                <el-select v-model="act.template" placeholder="选择模板" clearable style="width:100%">
                  <el-option v-for="t in actionTemplateOptions" :key="t.value" :label="t.label" :value="t.value" />
                </el-select>
              </div>
            </div>
            <div class="act-foot">
              <el-tag v-if="act.related_todo_id" type="success" size="small">
                已建待办 #{{ act.related_todo_id }}
              </el-tag>
              <el-tag v-else type="info" size="small">未建待办</el-tag>
              <div class="act-ops">
                <el-button size="small" @click="syncTodo(act)" :loading="act._syncing">
                  {{ ownerList(act.owner).includes(SELF_NAME) ? '创建个人待办' : '派发任务' }}
                </el-button>
                <el-button
                  v-if="act.related_todo_id"
                  size="small"
                  type="primary"
                  link
                  @click="goTodoCenter"
                >跳转待办中心 ›</el-button>
              </div>
            </div>
          </div>
        </div>


        <!-- 4. 会议附件 -->
        <div class="dw-section">
          <div class="pm-section-title">
            会议附件
            <span class="sec-sub">（发送通知 / 纪要时自动随邮件携带）</span>
            <el-button link type="primary" class="sec-act" @click="editFromDetail">管理附件</el-button>
          </div>
          <div v-if="!(detailMeeting.attachments || []).length" class="empty-hint">
            暂无附件，点「编辑」上传会议材料（同名文件自动替换）
          </div>
          <div v-else class="att-view-list">
            <div v-for="a in detailMeeting.attachments" :key="a.name" class="att-view-item">
              <el-button link type="primary" @click="downloadAttFromDetail(a)">{{ a.name }}</el-button>
              <span class="att-meta">{{ fmtAttSize(a.size) }} · {{ a.uploaded_at || '' }}</span>
            </div>
          </div>
        </div>

        <!-- 5. 知识备忘 -->
        <div class="dw-section">
          <div class="pm-section-title">
            会议纪要知识备忘
            <span class="sec-acts">
              <el-button
                type="primary"
                size="small"
                class="sec-act"
                :loading="sedimenting"
                @click="generateMemo"
              >{{ detailMeeting.obsidian_path ? '重新生成 Obsidian 备忘' : '生成 Obsidian 备忘' }}</el-button>
              <el-button
                v-if="detailMeeting.obsidian_path"
                type="danger"
                size="small"
                plain
                class="sec-act"
                :loading="deletingMemo"
                @click="deleteMemo"
              >删除纪要</el-button>
            </span>
          </div>
          <div v-if="detailMeeting.status === 'held' && !detailMeeting.obsidian_path" class="memo-alert">
            ⚠️ 该会议已召开但尚未归档纪要，建议尽快补录议题结论与待办后点击「生成 Obsidian 备忘」归档。
          </div>
          <div v-if="detailMeeting.obsidian_path" class="memo-path">
            <span class="memo-ico">📝</span>
            <code class="memo-code">{{ detailMeeting.obsidian_path }}</code>
            <el-button link type="primary" size="small" @click="openInObsidian">在 Obsidian 中查看</el-button>
            <el-button link type="primary" size="small" @click="copyPath">复制路径</el-button>
          </div>
          <div v-else class="empty-hint">尚未生成，点击右上按钮按会议模板写入 05-会议纪要</div>
        </div>

        <!-- 6. 关联业务知识 -->
        <div class="dw-section">
          <KnowledgeLinker
            source-type="meeting"
            :source-id="detailMeeting.id"
            :domain-code="detailMeeting.domain_code"
          />
        </div>
      </div>
      <template #footer>
        <el-button @click="detailVisible = false">关闭</el-button>
        <el-button
          v-if="detailMeeting?.status === 'planned'"
          type="warning"
          plain
          @click="openMailDialog('notice')"
        >✉ 发送会议通知</el-button>
        <el-button
          v-if="detailMeeting?.status === 'held'"
          type="success"
          plain
          @click="openMailDialog('minutes')"
        >✉ 发送会议纪要</el-button>
        <el-button type="primary" :loading="saving" @click="saveMinutes">保存纪要</el-button>
      </template>
    </el-drawer>

    <!-- 新增 / 编辑会议弹层（会议登记 / 通知基础信息） -->
    <el-dialog
      v-model="dialogVisible"
      :title="isEdit ? '编辑会议' : '新增会议'"
      width="760px"
      destroy-on-close
    >
      <el-form :model="form" :rules="rules" ref="formRef" label-width="100px">
        <el-form-item label="会议主题" prop="title">
          <el-input v-model="form.title" placeholder="如：集团客户拜访准备会" />
        </el-form-item>
        <el-row :gutter="14">
          <el-col :span="12">
            <el-form-item label="开始日期" prop="start_date">
              <el-date-picker
                v-model="form.start_date"
                type="date"
                value-format="YYYY-MM-DD"
                placeholder="开始日期"
                style="width: 100%"
              />
            </el-form-item>
          </el-col>
          <el-col :span="12">
            <el-form-item label="时间" label-width="56px" prop="start_hm">
              <el-input
                v-model="form.start_hm"
                placeholder="如 9"
                maxlength="6"
                style="width: 150px"
                @blur="form.start_hm = normalizeHm(form.start_hm)"
              />
            </el-form-item>
          </el-col>
        </el-row>
        <el-row :gutter="14">
          <el-col :span="12">
            <el-form-item label="结束日期" prop="end_date">
              <el-date-picker
                v-model="form.end_date"
                type="date"
                value-format="YYYY-MM-DD"
                placeholder="留空=开始日期"
                style="width: 100%"
              />
            </el-form-item>
          </el-col>
          <el-col :span="12">
            <el-form-item label="时间" label-width="56px" prop="end_hm">
              <el-input
                v-model="form.end_hm"
                placeholder="如 9"
                maxlength="6"
                style="width: 150px"
                @blur="form.end_hm = normalizeHm(form.end_hm)"
              />
            </el-form-item>
          </el-col>
        </el-row>
        <div class="time-hint">
          支持连续多天会议：结束日期与开始日期不同即跨天登记，月历将逐日连续标记。
          时间直接输数字即可：9 → 09:00、9点 → 09:00、9点半 / 930 → 09:30、1430 → 14:30；结束留空按下方时长推算。
        </div>
        <el-row :gutter="14">
          <el-col :span="12">
            <el-form-item label="会议地点">
              <el-input v-model="form.location" placeholder="会议室 / 线上链接" />
            </el-form-item>
          </el-col>
          <el-col :span="12">
            <el-form-item label="会议类型" prop="meeting_type">
              <el-select v-model="form.meeting_type" style="width: 100%">
                <el-option
                  v-for="t in meetingTypeOptions"
                  :key="t.name"
                  :label="t.name"
                  :value="t.name"
                />
              </el-select>
            </el-form-item>
          </el-col>
        </el-row>
        <el-row :gutter="14">
          <el-col :span="8">
            <el-form-item label="组织者" prop="host">
              <StaffSelect v-model="form.host" placeholder="组织者" />
            </el-form-item>
          </el-col>
          <el-col :span="8">
            <el-form-item label="召集人">
              <StaffSelect v-model="form.convener" placeholder="召集人" />
            </el-form-item>
          </el-col>
          <el-col :span="8">
            <el-form-item label="记录人">
              <StaffSelect v-model="form.recorder" placeholder="记录人" />
            </el-form-item>
          </el-col>
        </el-row>
        <el-row :gutter="14">
          <el-col :span="8">
            <el-form-item label="状态" prop="status">
              <el-select v-model="form.status" style="width: 100%">
                <el-option
                  v-for="s in statusOptions"
                  :key="s.value"
                  :label="s.label"
                  :value="s.value"
                />
              </el-select>
            </el-form-item>
          </el-col>
          <el-col :span="8">
            <el-form-item label="时长(分钟)">
              <el-input-number v-model="form.duration" :min="5" :step="5" style="width: 100%" />
            </el-form-item>
          </el-col>
        </el-row>
        <el-form-item label="参会人">
          <div class="attendee-row">
            <StaffSelect
              v-model="attendeeChips"
              multiple
              placeholder="选择参会人（支持手输）"
              class="attendee-select"
            />
            <el-select
              v-model="tplPick"
              class="attendee-tpl"
              placeholder="参会人模板"
              clearable
              :disabled="!form.meeting_type"
              @change="handleApplyTemplate"
            >
              <el-option
                v-for="t in formTemplates"
                :key="t.id"
                :label="`${t.name}（${t.member_count} 人）`"
                :value="t.id"
              />
            </el-select>
          </div>
        </el-form-item>
        <el-form-item label="参会注意点">
          <el-input
            v-model="form.attendee_notes"
            type="textarea"
            :rows="2"
            placeholder="会议通知的补充事项 / 参会注意点"
          />
        </el-form-item>
        <el-form-item label="缺席人/请假">
          <el-input
            v-model="form.absentees"
            type="textarea"
            :rows="2"
            placeholder="未能参会的人员及原因（选填）"
          />
        </el-form-item>
        <el-row :gutter="14">
          <el-col :span="12">
            <el-form-item label="关联需求">
              <el-input v-model="form.related_req_id" placeholder="如 REQ-2026-0718" />
            </el-form-item>
          </el-col>
          <el-col :span="12">
            <el-form-item label="关联工单">
              <el-input v-model="form.related_ticket_no" placeholder="如 OP-2026-0456" />
            </el-form-item>
          </el-col>
        </el-row>
        <el-form-item label="业务领域" prop="domain_code">
          <BusinessDomainSelect v-model="form.domain_code" />
        </el-form-item>
        <el-form-item label="附件">
          <div class="att-edit">
            <div v-if="!formExistingAtts.length && !formStagedFiles.length && !formPendingDelete.length" class="empty-hint">
              无附件，可上传会议材料；发送会议通知 / 纪要时将自动随邮件携带
            </div>
            <div v-else class="att-chips">
              <el-tag
                v-for="a in formExistingAtts"
                :key="'e-' + a.name"
                closable
                :title="`点击文件名下载；点 × 移除（保存后生效）`"
                @close="markDeleteAttachment(a)"
              >
                <a class="att-link" @click.stop="downloadAttFromForm(a)">{{ a.name }}（{{ fmtAttSize(a.size) }}）</a>
              </el-tag>
              <el-tag
                v-for="f in formStagedFiles"
                :key="'s-' + f.name"
                type="success"
                closable
                title="待保存的新附件"
                @close="removeStagedFile(f.name)"
              >
                {{ f.name }}（{{ fmtAttSize(f.size) }}）· 待保存
              </el-tag>
              <el-tag
                v-for="n in formPendingDelete"
                :key="'d-' + n"
                type="danger"
                title="点击恢复该附件"
                @click="undoDeleteAttachment(n)"
              >
                已移除待保存：{{ n }}
              </el-tag>
            </div>
            <div class="att-actions">
              <el-button size="small" @click="pickAttFiles">上传附件</el-button>
              <input ref="attFileInput" type="file" multiple style="display: none" @change="onAttFilesPicked" />
              <span class="att-hint">新附件与移除在点「保存」后生效（取消弹窗不变更）；同名上传自动替换原附件。</span>
            </div>
          </div>
        </el-form-item>
        <el-form-item label="会议议题">
          <div class="ag-edit-list">
            <div v-for="(ag, i) in formAgendas" :key="i" class="ag-card">
              <div class="ag-head">
                <span class="ag-idx">议题 {{ i + 1 }}</span>
                <el-button link type="danger" @click="removeFormAgenda(i)">移除</el-button>
              </div>
              <el-input v-model="ag.topic" placeholder="议题标题" class="ag-input" />
              <label class="ag-label">议题背景说明</label>
              <el-input v-model="ag.background" type="textarea" :rows="2" placeholder="本议题的背景情况（可选）" class="ag-input" />
              <label class="ag-label">商讨结论</label>
              <el-input v-model="ag.conclusion" type="textarea" :rows="3" placeholder="本议题的结论/决议（可会后补录）" />
            </div>
            <el-button link type="primary" class="sec-act" @click="addFormAgenda">＋ 添加议题</el-button>
            <div v-if="!formAgendas.length" class="empty-hint">暂无议题，点击左上添加</div>
          </div>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="dialogVisible = false">取消</el-button>
        <el-button type="primary" @click="handleSubmit">保存</el-button>
      </template>
    </el-dialog>

    <!-- 会议类型管理弹窗（唯一真相源 = pmwb_meeting_type，即改即存） -->
    <el-dialog v-model="typeMgrVisible" title="会议类型管理" width="820px" destroy-on-close>
      <el-tabs v-model="typeMgrTab">
        <el-tab-pane label="会议类型" name="type">
      <div class="type-add-bar">
        <el-input
          v-model="typeNew.name"
          placeholder="新类型名称（如：项目评审）"
          maxlength="64"
          style="width: 220px"
          @keyup.enter="handleAddType"
        />
        <el-select v-model="typeNew.color" style="width: 120px">
          <el-option v-for="c in typeColorDefs" :key="c.value" :value="c.value">
            <span class="type-color-dot" :class="'dot-' + c.value"></span>{{ c.label }}
          </el-option>
        </el-select>
        <el-input-number
          v-model="typeNew.sort_order"
          :min="0"
          :step="10"
          controls-position="right"
          style="width: 110px"
        />
        <el-button type="primary" @click="handleAddType">＋ 新增</el-button>
      </div>
      <el-table :data="typeList" size="small" v-loading="typeLoading">
        <el-table-column label="类型名称" min-width="170">
          <template #default="{ row }">
            <el-input v-model="row.name" maxlength="64" @change="handleSaveType(row)" />
          </template>
        </el-table-column>
        <el-table-column label="展示色" width="120">
          <template #default="{ row }">
            <el-select v-model="row.color" @change="handleSaveType(row)">
              <el-option v-for="c in typeColorDefs" :key="c.value" :value="c.value">
                <span class="type-color-dot" :class="'dot-' + c.value"></span>{{ c.label }}
              </el-option>
            </el-select>
          </template>
        </el-table-column>
        <el-table-column label="排序" width="120">
          <template #default="{ row }">
            <el-input-number
              v-model="row.sort_order"
              :min="0"
              :step="10"
              controls-position="right"
              @change="handleSaveType(row)"
            />
          </template>
        </el-table-column>
        <el-table-column label="引用" width="70" align="center">
          <template #default="{ row }">{{ row.ref_count }}</template>
        </el-table-column>
        <el-table-column label="启用" width="80" align="center">
          <template #default="{ row }">
            <el-switch v-model="row.enabled" @change="handleSaveType(row)" />
          </template>
        </el-table-column>
        <el-table-column label="操作" width="80" align="center">
          <template #default="{ row }">
            <el-button link type="danger" :disabled="row.ref_count > 0" @click="handleDeleteType(row)">
              删除
            </el-button>
          </template>
        </el-table-column>
      </el-table>
      <div class="type-mgr-tip">
        改名自动级联更新存量会议；被会议引用的类型不可删除，请改用「停用」（停用后新登记不可选，存量会议保留展示）。
      </div>
        </el-tab-pane>

        <el-tab-pane label="参会人模板" name="attendee">
          <div class="type-add-bar">
            <el-select
              v-model="tplTypeFilter"
              placeholder="选择会议类型"
              style="width: 160px"
              @change="loadTemplateList"
            >
              <el-option
                v-for="t in meetingTypeOptions"
                :key="t.name"
                :label="t.name"
                :value="t.name"
              />
            </el-select>
            <el-input
              v-model="tplNew.name"
              placeholder="模板名称（如：需求评审标配组）"
              maxlength="64"
              style="width: 220px"
            />
            <StaffSelect
              v-model="tplNew.members"
              multiple
              placeholder="选择成员"
              class="tpl-member-picker"
            />
            <el-button
              type="primary"
              :disabled="!tplTypeFilter || !tplNew.name.trim()"
              @click="handleCreateTemplate"
            >
              ＋ 新增
            </el-button>
          </div>
          <el-table :data="templateList" size="small" v-loading="tplLoading" empty-text="该类型下暂无模板">
            <el-table-column label="模板名称" min-width="150">
              <template #default="{ row }">
                <el-input v-model="row.name" maxlength="64" @change="handleSaveTemplate(row)" />
              </template>
            </el-table-column>
            <el-table-column label="成员（点击增删，自动保存）" min-width="300">
              <template #default="{ row }">
                <StaffSelect v-model="row.members" multiple @change="handleSaveTemplate(row)" />
              </template>
            </el-table-column>
            <el-table-column label="排序" width="100">
              <template #default="{ row }">
                <el-input-number
                  v-model="row.sort_order"
                  :min="0"
                  :step="10"
                  controls-position="right"
                  @change="handleSaveTemplate(row)"
                />
              </template>
            </el-table-column>
            <el-table-column label="启用" width="70" align="center">
              <template #default="{ row }">
                <el-switch v-model="row.enabled" @change="handleSaveTemplate(row)" />
              </template>
            </el-table-column>
            <el-table-column label="操作" width="70" align="center">
              <template #default="{ row }">
                <el-button link type="danger" @click="handleDeleteTemplate(row)">删除</el-button>
              </template>
            </el-table-column>
          </el-table>
          <div class="type-mgr-tip">
            模板挂在会议类型下：会议弹窗选中类型后，模板下拉只列该类型的启用模板；填入为「追加去重」，不会清掉已手选的人。
          </div>
        </el-tab-pane>
      </el-tabs>
    </el-dialog>

    <!-- 会议邮件弹窗（通知 / 纪要）：统一发件组件，Markdown 编辑 + 实时 HTML 预览 -->
    <MailComposeDialog
      v-model="mailVisible"
      :title="mailType === 'notice' ? '发送会议通知' : '发送会议纪要'"
      :default-to="mailTo"
      :default-cc="mailCcList"
      :default-subject="mailSubject"
      :default-body="mailBody"
      :scene="mailType === 'notice' ? 'meeting_notice' : 'meeting_minutes'"
      :variables="mailVariables"
      :custom-send="onComposeSend"
      :with-attachments="true"
      :default-attachments="mailAttachments"
    />
  </div>
</template>

<script setup>
import { ref, reactive, computed, onMounted, watch } from 'vue'
import { useRouter, useRoute } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { meetingApi } from '@/api/meeting'
import StaffSelect from '@/components/Common/StaffSelect.vue'
import MailComposeDialog from '@/components/Common/MailComposeDialog.vue'
import BusinessDomainSelect from '@/components/Common/BusinessDomainSelect.vue'
import KnowledgeLinker from '@/components/Common/KnowledgeLinker.vue'
import PageHeader from '@/components/Common/PageHeader.vue'
import { ownerList, ownerText, ownerLabel } from '@/utils/owner.js'
import { downloadWithAuth } from '@/utils/download.js'
import { domainOptions } from '@/constants/statusConfig.js'

const router = useRouter()
const route = useRoute()
const currentUser = '陈大海'
const SELF_NAME = '陈大海'  // 与后端 settings.SELF_NAME 对齐，用于会议任务归属判断

const loading = ref(false)
const activeView = ref('cal')
const keyword = ref('')
const filterType = ref('')
const filterStatus = ref('')
const currentDate = ref(new Date())

const detailVisible = ref(false)
const detailLoading = ref(false)
const detailMeeting = ref(null)
const saving = ref(false)
const sedimenting = ref(false)

const dialogVisible = ref(false)
const isEdit = ref(false)
const formRef = ref(null)
const attendeeChips = ref([])
const formAgendas = ref([])

const meetings = ref([])

const viewDefs = [
  { key: 'cal', label: '月历视图' },
  { key: 'list', label: '会议列表' },
  { key: 'mine', label: '我的会议' },
]

// 会议类型 —— 唯一源 = 后端字典表 pmwb_meeting_type（/meetings/types/options），
// 类型值直接落中文名；本页不再硬编码类型枚举（原本地数组已废除）。
const meetingTypeOptions = ref([])
const loadMeetingTypeOptions = async () => {
  try {
    const res = await meetingApi.listMeetingTypeOptions()
    meetingTypeOptions.value = res || []
  } catch (e) {
    /* 静默：下拉失败时保留空选项，类型管理入口可重试 */
  }
}

/* ── 会议类型管理弹窗 ── */
const typeMgrVisible = ref(false)
const typeMgrTab = ref('type')
const typeLoading = ref(false)
const typeList = ref([])
const typeNew = reactive({ name: '', color: 'blue', sort_order: 0 })
const typeColorDefs = [
  { value: 'amber', label: '琥珀' },
  { value: 'red', label: '红' },
  { value: 'blue', label: '蓝' },
  { value: 'green', label: '绿' },
  { value: 'purple', label: '紫' },
  { value: 'gray', label: '灰' },
]

const loadTypeList = async () => {
  typeLoading.value = true
  try {
    const res = await meetingApi.listMeetingTypes()
    typeList.value = res || []
  } catch (e) {
    ElMessage.error('加载类型失败')
  } finally {
    typeLoading.value = false
  }
}
watch(typeMgrVisible, (v) => {
  if (!v) return
  loadTypeList()
  // 模板 tab：默认定位到当前会议类型，未选则取第一个类型
  if (!tplTypeFilter.value) tplTypeFilter.value = form.meeting_type || meetingTypeOptions.value[0]?.name || ''
  if (tplTypeFilter.value) loadTemplateList()
})

const handleAddType = async () => {
  const name = (typeNew.name || '').trim()
  if (!name) {
    ElMessage.warning('请输入类型名称')
    return
  }
  try {
    await meetingApi.createMeetingType({ name, color: typeNew.color, sort_order: typeNew.sort_order })
    ElMessage.success(`类型「${name}」已创建`)
    typeNew.name = ''
    await Promise.all([loadTypeList(), loadMeetingTypeOptions()])
  } catch (e) {
    ElMessage.error(e?.message || '创建失败')
  }
}

const handleSaveType = async (row) => {
  try {
    await meetingApi.updateMeetingType(row.id, {
      name: (row.name || '').trim(),
      color: row.color,
      sort_order: row.sort_order,
      enabled: row.enabled,
    })
    await loadMeetingTypeOptions()
  } catch (e) {
    ElMessage.error(e?.message || '保存失败')
    await loadTypeList()
  }
}

const handleDeleteType = async (row) => {
  try {
    await ElMessageBox.confirm(`确认删除类型「${row.name}」？`, '删除确认', { type: 'warning' })
  } catch {
    return
  }
  try {
    await meetingApi.deleteMeetingType(row.id)
    ElMessage.success('已删除')
    await Promise.all([loadTypeList(), loadMeetingTypeOptions()])
  } catch (e) {
    ElMessage.error(e?.message || '删除失败')
  }
}

/* ── 参会人预制模板（挂会议类型，一键批量填入）── */
const tplLoading = ref(false)
const templateList = ref([])
const tplTypeFilter = ref('')
const tplNew = reactive({ name: '', members: [] })
const formTemplates = ref([])   // 会议弹窗：当前会议类型下的启用模板
const tplPick = ref('')         // 会议弹窗：模板下拉选中值（选完即重置，便于重复应用）

const loadTemplateList = async () => {
  if (!tplTypeFilter.value) {
    templateList.value = []
    return
  }
  tplLoading.value = true
  try {
    const res = await meetingApi.listAttendeeTemplates({ meeting_type: tplTypeFilter.value })
    templateList.value = res || []
  } catch (e) {
    ElMessage.error('加载参会人模板失败')
  } finally {
    tplLoading.value = false
  }
}

// 会议弹窗：随会议类型联动（改类型即刷新，未选类型则清空）
const loadFormTemplates = async () => {
  tplPick.value = ''
  if (!form.meeting_type) {
    formTemplates.value = []
    return
  }
  try {
    const res = await meetingApi.listAttendeeTemplates({
      meeting_type: form.meeting_type,
      enabled_only: true,
    })
    formTemplates.value = res || []
  } catch (e) {
    formTemplates.value = []
  }
}

const handleApplyTemplate = (id) => {
  const tpl = formTemplates.value.find((t) => t.id === id)
  if (!tpl) return
  const merged = [...attendeeChips.value]
  let added = 0
  ;(tpl.members || []).forEach((name) => {
    if (!merged.includes(name)) {
      merged.push(name)
      added += 1
    }
  })
  attendeeChips.value = merged
  ElMessage.success(
    added ? `已填入「${tpl.name}」${added} 人` : `「${tpl.name}」成员均已在名单中`
  )
  tplPick.value = '' // 重置，便于再次追加其它模板
}

const handleCreateTemplate = async () => {
  const name = (tplNew.name || '').trim()
  if (!tplTypeFilter.value) return ElMessage.warning('请先选择会议类型')
  if (!name) return ElMessage.warning('请输入模板名称')
  try {
    await meetingApi.createAttendeeTemplate({
      meeting_type: tplTypeFilter.value,
      name,
      members: tplNew.members || [],
    })
    ElMessage.success(`模板「${name}」已创建`)
    tplNew.name = ''
    tplNew.members = []
    await Promise.all([loadTemplateList(), loadFormTemplates()])
  } catch (e) {
    ElMessage.error(e?.message || '创建失败')
  }
}

const handleSaveTemplate = async (row) => {
  try {
    await meetingApi.updateAttendeeTemplate(row.id, {
      name: (row.name || '').trim(),
      members: row.members || [],
      sort_order: row.sort_order,
      enabled: row.enabled,
    })
    if (tplTypeFilter.value === form.meeting_type) loadFormTemplates()
  } catch (e) {
    ElMessage.error(e?.message || '保存失败')
    await loadTemplateList()
  }
}

const handleDeleteTemplate = async (row) => {
  try {
    await ElMessageBox.confirm(`确认删除模板「${row.name}」？`, '删除确认', { type: 'warning' })
  } catch {
    return
  }
  try {
    await meetingApi.deleteAttendeeTemplate(row.id)
    ElMessage.success('已删除')
    await Promise.all([loadTemplateList(), loadFormTemplates()])
  } catch (e) {
    ElMessage.error(e?.message || '删除失败')
  }
}

// 会议状态 —— 唯一源 = 后端注册表 meeting 域。
// 原本地数组写作「计划中 / 没参会」，与 TodoView 等处 <StatusBadge module="meeting">
// 展示的注册表文案「已计划 / 未参会」不一致；收敛后全站统一。
const statusOptions = computed(() => domainOptions('meeting'))
const statusLabel = (s) => statusOptions.value.find((x) => x.value === s)?.label || s || '—'

const actionCategoryOptions = [
  { value: 'requirement', label: '需求' },
  { value: 'ticket', label: '开发工单' },
  { value: 'operation', label: '运营' },
  { value: 'meeting', label: '会议' },
  { value: 'study', label: '学习' },
  { value: 'other', label: '其他' },
]

const actionTemplateOptions = [
  { value: '个人普通待办模板', label: '个人普通待办模板' },
  { value: '厂家团队待办模板', label: '厂家团队待办模板' },
  { value: '领导交办待办模板', label: '领导交办待办模板' },
]

const actionStatusOptions = [
  { value: 'pending', label: '待办', type: 'info' },
  { value: 'in_progress', label: '进行中', type: 'warning' },
  { value: 'done', label: '已完成', type: 'success' },
  { value: 'not_attended', label: '没参会', type: 'danger' },
]

const statusMeta = {
  planned: { label: '计划中', cls: 'blue' },
  held: { label: '已召开', cls: 'green' },
  cancelled: { label: '已取消', cls: 'gray' },
  not_attended: { label: '没参会', cls: 'danger' },
}
const statusMetaOf = (s) => statusMeta[s] || { label: s || '—', cls: 'gray' }

// 展示色：优先取字典表 color，未知类型按名称稳定散列到色板（保证同类型同色）
const FALLBACK_COLORS = ['blue', 'amber', 'green', 'purple', 'red', 'gray']
const colorHash = (s) => {
  let h = 0
  for (const ch of String(s || '')) h = (h * 31 + ch.charCodeAt(0)) >>> 0
  return FALLBACK_COLORS[h % FALLBACK_COLORS.length]
}
const typeColorMap = computed(() => {
  const map = {}
  for (const t of meetingTypeOptions.value) map[t.name] = t.color || 'blue'
  return map
})
const typeTagCls = (t) => typeColorMap.value[t] || colorHash(t)
const typeDotClass = (t) => typeTagCls(t)
const typeText = (t) => t || '其他'

const avColors = ['#2f6fed', '#0f9d6b', '#d98a1f', '#7c3aed', '#d9544d', '#3b82f6']
const avatarChar = (name) => (name ? name.charAt(0) : '?')

/* ── 时间格式化辅助 ── */
const pad = (n) => String(n).padStart(2, '0')
const toDate = (v) => (v instanceof Date ? v : v ? new Date(v) : null)
const dateKeyOf = (v) => {
  const d = toDate(v)
  return d && !isNaN(d.getTime())
    ? `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`
    : ''
}
const formatTime = (v) => {
  const d = toDate(v)
  return d && !isNaN(d.getTime()) ? `${pad(d.getHours())}:${pad(d.getMinutes())}` : '—'
}
const formatDateMD = (v) => {
  const d = toDate(v)
  return d && !isNaN(d.getTime()) ? `${pad(d.getMonth() + 1)}/${pad(d.getDate())}` : '—'
}
const formatDateTime = (v) => {
  const d = toDate(v)
  return d && !isNaN(d.getTime())
    ? `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`
    : '—'
}
/* 多天会议判定：结束日期与开始日期不同即跨天（月历逐日连续标记的口径与此一致） */
const isMultiDay = (m) => {
  const s = dateKeyOf(m?.start_time)
  const e = m?.end_time ? dateKeyOf(m.end_time) : s
  return !!s && !!e && s !== e
}
const durationText = (m) => {
  if (!m || !m.start_time || !m.end_time) return '—'
  const s = toDate(m.start_time)
  const e = toDate(m.end_time)
  if (isNaN(s) || isNaN(e)) return '—'
  if (isMultiDay(m)) {
    const dayMs = new Date(e.getFullYear(), e.getMonth(), e.getDate()) - new Date(s.getFullYear(), s.getMonth(), s.getDate())
    const days = Math.round(dayMs / 86400000) + 1
    const mins = Math.round((e - s) / 60000)
    return `跨 ${days} 天 · 共 ${Math.floor(mins / 60)} 小时${mins % 60 ? ' ' + (mins % 60) + ' 分' : ''}`
  }
  const mins = Math.round((e - s) / 60000)
  if (mins < 60) return mins + ' 分钟'
  return Math.floor(mins / 60) + ' 小时' + (mins % 60 ? ' ' + (mins % 60) + ' 分' : '')
}
const toIso = (v) => {
  if (!v) return null
  const d = toDate(v)
  return d && !isNaN(d.getTime()) ? d.toISOString() : null
}

/* 本地时间（Asia/Shanghai, UTC+8）naive 字符串：全链路统一用本地时间，避免时区偏移 bug */
const formatLocal = (v) => {
  const d = toDate(v)
  if (!d || isNaN(d.getTime())) return ''
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`
}

/* ── 派生数据 ── */
const filteredMeetings = computed(() => {
  const kw = keyword.value.trim().toLowerCase()
  let list = meetings.value
  if (kw) {
    list = list.filter((m) => {
      const hay = [
        m.title,
        m.host,
        m.convener,
        m.location,
        m.meeting_id,
        ...((m.attendees || []).map((a) => a.name)),
      ]
        .filter(Boolean)
        .join(' ')
        .toLowerCase()
      return hay.includes(kw)
    })
  }
  if (filterType.value) list = list.filter((m) => m.meeting_type === filterType.value)
  if (filterStatus.value) list = list.filter((m) => m.status === filterStatus.value)
  return list.slice().sort((a, b) => (dateKeyOf(a.start_time) < dateKeyOf(b.start_time) ? 1 : -1))
})

const listMeetings = computed(() => filteredMeetings.value)
const mineMeetings = computed(() =>
  filteredMeetings.value.filter(
    (m) =>
      m.host === currentUser ||
      m.convener === currentUser ||
      (m.attendees || []).some((a) => a.name === currentUser)
  )
)

/* 列表 / 我的会议 客户端分页（月历仍需全量数据，故分页仅作用于表格展示） */
const listPage = ref(1)
const listPageSize = ref(20)
const minePage = ref(1)
const minePageSize = ref(20)
const pagedListMeetings = computed(() => {
  const arr = listMeetings.value
  const start = (listPage.value - 1) * listPageSize.value
  return arr.slice(start, start + listPageSize.value)
})
const pagedMineMeetings = computed(() => {
  const arr = mineMeetings.value
  const start = (minePage.value - 1) * minePageSize.value
  return arr.slice(start, start + minePageSize.value)
})
// 过滤条件变化时回到第一页
watch(filteredMeetings, () => {
  listPage.value = 1
  minePage.value = 1
})

const isMine = (m) =>
  m.host === currentUser ||
  m.convener === currentUser ||
  (m.attendees || []).some((a) => a.name === currentUser)

/* 周范围 */
const weekRange = computed(() => {
  const now = new Date()
  const dow = (now.getDay() + 6) % 7
  const monday = new Date(now.getFullYear(), now.getMonth(), now.getDate() - dow)
  const sunday = new Date(monday.getFullYear(), monday.getMonth(), monday.getDate() + 6)
  return {
    start: `${monday.getFullYear()}-${pad(monday.getMonth() + 1)}-${pad(monday.getDate())}`,
    end: `${sunday.getFullYear()}-${pad(sunday.getMonth() + 1)}-${pad(sunday.getDate())}`,
  }
})
const todayKey = computed(() => dateKeyOf(new Date()))

const weekCount = computed(
  () =>
    meetings.value.filter((m) => {
      const k = dateKeyOf(m.start_time)
      return k >= weekRange.value.start && k <= weekRange.value.end
    }).length
)
const plannedCount = computed(() => meetings.value.filter((m) => m.status === 'planned').length)
const mineCount = computed(() => meetings.value.filter(isMine).length)
const noteCount = computed(() => meetings.value.filter((m) => m.obsidian_path).length)

const monthKey = computed(() => {
  const y = currentDate.value.getFullYear()
  const m = currentDate.value.getMonth() + 1
  return `${y}-${pad(m)}`
})
const monthCount = computed(
  () => meetings.value.filter((m) => dateKeyOf(m.start_time).startsWith(monthKey.value)).length
)
const monthMine = computed(
  () => mineMeetings.value.filter((m) => dateKeyOf(m.start_time).startsWith(monthKey.value)).length
)
const monthNote = computed(
  () =>
    meetings.value.filter(
      (m) => dateKeyOf(m.start_time).startsWith(monthKey.value) && m.obsidian_path
    ).length
)

/* 月历网格 */
const dowLabels = ['一', '二', '三', '四', '五', '六', '日']
const calTitle = computed(
  () => `${currentDate.value.getFullYear()} 年 ${currentDate.value.getMonth() + 1} 月`
)
/* 多天会议：开始日 ~ 结束日之间每一天都连续标记 */
const meetingCoversDay = (mt, key) => {
  const sk = dateKeyOf(mt.start_time)
  if (!sk) return false
  const ek = mt.end_time ? dateKeyOf(mt.end_time) : sk
  return key >= sk && key <= ek
}
const calendarDays = computed(() => {
  const y = currentDate.value.getFullYear()
  const m = currentDate.value.getMonth()
  const first = new Date(y, m, 1)
  const startDow = (first.getDay() + 6) % 7
  const start = new Date(y, m, 1 - startDow)
  const days = []
  for (let i = 0; i < 42; i++) {
    const d = new Date(start.getFullYear(), start.getMonth(), start.getDate() + i)
    const key = dateKeyOf(d)
    days.push({
      date: d,
      dayNum: d.getDate(),
      inMonth: d.getMonth() === m,
      isToday: key === todayKey.value,
      key,
      dayMeetings: meetings.value.filter((mt) => meetingCoversDay(mt, key)),
    })
  }
  return days
})

const todayLabel = computed(() => formatDateMD(new Date()))
// 月历选中日期（默认今天），点击日期单元格切换右侧展示的会议
const selectedDateKey = ref(todayKey.value)
const selectedMeetings = computed(() =>
  meetings.value
    .filter((m) => meetingCoversDay(m, selectedDateKey.value))
    .sort((a, b) => (a.start_time < b.start_time ? -1 : 1))
)
const selectedDateLabel = computed(() => {
  if (selectedDateKey.value === todayKey.value) return '今日会议 · ' + formatDateMD(new Date())
  const parts = selectedDateKey.value.split('-').map(Number)
  if (parts.length === 3) {
    const dt = new Date(parts[0], parts[1] - 1, parts[2])
    const wd = ['日', '一', '二', '三', '四', '五', '六'][dt.getDay()]
    return `${parts[1]}/${parts[2]} 周${wd}会议`
  }
  return '选中日会议'
})
const goTodaySelection = () => { selectedDateKey.value = todayKey.value }
const upcomingMeetings = computed(() =>
  meetings.value
    .filter((m) => m.status === 'planned' && dateKeyOf(m.start_time) >= todayKey.value)
    .sort((a, b) => (a.start_time < b.start_time ? -1 : 1))
    .slice(0, 6)
)

// 待归档纪要：已召开但未生成纪要，且需要纪要（minutes_required 非 false）的会议
const pendingSedimentMeetings = computed(() =>
  meetings.value
    .filter((m) => m.status === 'held' && !m.obsidian_path && m.minutes_required !== false)
    .sort((a, b) => (a.start_time < b.start_time ? 1 : -1))
    .slice(0, 6)
)

const lineCls = (status) =>
  status === 'held' ? 'green' : status === 'planned' ? 'amber' : ''
const relatedLinks = (m) => [m?.related_req_id, m?.related_ticket_no].filter(Boolean)

/* ── API 调用 ── */
const loadMeetings = async () => {
  loading.value = true
  try {
    const res = await meetingApi.listMeetings({ page: 1, page_size: 999 })
    meetings.value = res.items || []
  } catch (e) {
    ElMessage.error('加载会议失败')
  } finally {
    loading.value = false
  }
}

const openDetail = async (id) => {
  detailVisible.value = true
  detailLoading.value = true
  detailMeeting.value = null
  try {
    const m = await meetingApi.getMeeting(id)
    if (!m.agendas) m.agendas = []
    if (!m.actions) m.actions = []
    detailMeeting.value = m
  } catch (e) {
    ElMessage.error('加载会议详情失败')
  } finally {
    detailLoading.value = false
  }
}

const editFromDetail = () => {
  if (detailMeeting.value) {
    detailVisible.value = false
    handleEdit(detailMeeting.value)
  }
}

const handleDelete = (row) => {
  ElMessageBox.confirm(`确定删除会议「${row.title}」吗？`, '提示', {
    confirmButtonText: '确定',
    cancelButtonText: '取消',
    type: 'warning',
  })
    .then(async () => {
      await meetingApi.deleteMeeting(row.id)
      ElMessage.success('删除成功')
      loadMeetings()
    })
    .catch(() => {})
}

/* ── 月历导航 ── */
const prevMonth = () =>
  (currentDate.value = new Date(currentDate.value.getFullYear(), currentDate.value.getMonth() - 1, 1))
const nextMonth = () =>
  (currentDate.value = new Date(currentDate.value.getFullYear(), currentDate.value.getMonth() + 1, 1))
const goToday = () => (currentDate.value = new Date())
const onCellClick = (cell) => {
  selectedDateKey.value = cell.key
}

// 标记会议「无需纪要」：开完会但不需要记录纪要，从待归档列表移除
const markNoMinutes = async (m) => {
  try {
    await meetingApi.updateMeeting(m.id, { minutes_required: false })
    ElMessage.success('已标记为「无需纪要」')
    loadMeetings()
  } catch (e) {
    ElMessage.error('操作失败，请重试')
  }
}

// 日列表行内更改会议状态（唯一源 = statusOptions / 后端注册表）
const changeMeetingStatus = async (m, status) => {
  if (!status || status === m.status) return
  try {
    await meetingApi.updateMeeting(m.id, { status })
    ElMessage.success(`「${m.title}」状态已改为 ${statusLabel(status)}`)
    await loadMeetings()
    if (detailVisible.value && detailMeeting.value?.id === m.id) {
      detailMeeting.value = await meetingApi.getMeeting(m.id)
    }
  } catch (e) {
    ElMessage.error(e?.response?.data?.message || '状态更新失败，请重试')
  }
}

/* ── 纪要编辑器：议题 / 待办 ── */
const addAgenda = () => {
  if (!detailMeeting.value.agendas) detailMeeting.value.agendas = []
  detailMeeting.value.agendas.push({
    seq: detailMeeting.value.agendas.length + 1,
    topic: '',
    conclusion: '',
    division: '',
    background: '',
  })
}
const removeAgenda = (i) => detailMeeting.value.agendas.splice(i, 1)

/* 创建弹窗：结构化议题（议题标题 + 商讨结论） */
const addFormAgenda = () => {
  formAgendas.value.push({ seq: formAgendas.value.length + 1, topic: '', conclusion: '', division: '', background: '' })
}
const removeFormAgenda = (i) => formAgendas.value.splice(i, 1)

const addAction = () => {
  if (!detailMeeting.value.actions) detailMeeting.value.actions = []
  detailMeeting.value.actions.push({
    content: '',
    owner: [],
    due_date: null,
    status: 'pending',
    category: 'meeting',
    template: '',
    related_todo_id: null,
  })
}
const removeAction = (i) => detailMeeting.value.actions.splice(i, 1)

const syncTodo = async (act) => {
  if (act.id == null) {
    ElMessage.warning('请先「保存纪要」再创建/派发任务')
    return
  }
  if (!ownerList(act.owner).length) {
    ElMessage.warning('请先指定行动项负责人')
    return
  }
  act._syncing = true
  try {
    const res = await meetingApi.syncActionTodo(detailMeeting.value.id, act.id)
    if (res.personal) {
      act.related_todo_id = res.todo_id
      ElMessage.success(res.created ? '已创建个人待办' : '个人待办已存在')
    } else {
      ElMessage.success(res.message || '已作为团队任务派发')
    }
  } catch (e) {
    ElMessage.error(e?.response?.data?.message || '操作失败')
  } finally {
    act._syncing = false
  }
}

const goTodoCenter = () => router.push('/reminder-center')

/* 生成 Obsidian 纪要备忘（强制覆盖，内容更新后重新生成即同步） */
const generateMemo = async () => {
  if (!detailMeeting.value?.id) return
  sedimenting.value = true
  try {
    const res = await meetingApi.sedimentMeeting(detailMeeting.value.id, true)
    detailMeeting.value.obsidian_path = res.obsidian_path
    ElMessage.success('已按会议模板写入 05-会议纪要')
    loadMeetings()
  } catch (e) {
    ElMessage.error(e?.response?.data?.message || '生成备忘失败')
  } finally {
    sedimenting.value = false
  }
}

/* 删除会议纪要：清理文件 / 索引 / 关联 */
const deletingMemo = ref(false)
const deleteMemo = async () => {
  if (!detailMeeting.value?.id) return
  try {
    await ElMessageBox.confirm(
      `确定删除该会议纪要吗？将同时清理 Obsidian 文件、知识索引与关联记录。`,
      '删除确认',
      { type: 'warning' },
    )
  } catch {
    return
  }
  deletingMemo.value = true
  try {
    await meetingApi.deleteMeetingMinutes(detailMeeting.value.id)
    detailMeeting.value.obsidian_path = null
    ElMessage.success('纪要已删除')
    loadMeetings()
  } catch (e) {
    ElMessage.error(e?.response?.data?.message || '删除失败')
  } finally {
    deletingMemo.value = false
  }
}
const copyPath = async () => {
  try {
    await navigator.clipboard.writeText(detailMeeting.value.obsidian_path)
    ElMessage.success('路径已复制')
  } catch {
    ElMessage.info(detailMeeting.value.obsidian_path)
  }
}

/* 在 Obsidian 中打开纪要（obsidian:// 协议） */
const openInObsidian = () => {
  const p = detailMeeting.value?.obsidian_path
  if (!p) return
  // obsidian://open?vault=<vault>&file=<相对路径不含扩展名>
  const vault = '知识图谱'
  const file = p.replace(/\.md$/, '')
  const url = `obsidian://open?vault=${encodeURIComponent(vault)}&file=${encodeURIComponent(file)}`
  window.open(url, '_blank')
}

/* 保存纪要（议题 / 待办 / 摘要） */
const saveMinutes = async () => {
  if (!detailMeeting.value?.id) return
  saving.value = true
  const m = detailMeeting.value
  const payload = {
    title: m.title,
    meeting_type: m.meeting_type,
    status: m.status,
    start_time: formatLocal(m.start_time),
    end_time: formatLocal(m.end_time),
    location: m.location || null,
    host: m.host || null,
    convener: m.convener || null,
    recorder: m.recorder || null,
    absentees: m.absentees || null,
    attendee_notes: m.attendee_notes || null,
    summary: m.summary || null,
    related_req_id: m.related_req_id || null,
    related_ticket_no: m.related_ticket_no || null,
    agendas: (m.agendas || []).map((a, i) => ({
      seq: i + 1,
      topic: a.topic || '',
      conclusion: a.conclusion || null,
      division: a.division || null,
      background: a.background || null,
    })),
    actions: (m.actions || []).map((a) => ({
      id: a.id,
      content: a.content,
      owner: ownerText(a.owner) || null,
      due_date: a.due_date || null,
      status: a.status || 'pending',
      category: a.category || null,
      template: a.template || null,
    })),
  }
  try {
    await meetingApi.updateMeeting(m.id, payload)
    ElMessage.success('纪要已保存')
    await openDetail(m.id)
    loadMeetings()
  } catch (e) {
    ElMessage.error(e?.response?.data?.message || '保存失败')
  } finally {
    saving.value = false
  }
}

/* ── 一键发送会议邮件（通知 / 纪要） ── */
const mailVisible = ref(false)
const mailMeeting = ref(null) // 发信目标会议（详情抽屉或日列表行，避免依赖抽屉打开态）
const mailType = ref('notice') // notice | minutes
const mailTo = ref([]) // string[]: 邮箱优先，无邮箱回退姓名
const mailCcList = ref([]) // string[]
const mailSubject = ref('')
const mailBody = ref('')
const mailVariables = ref({})
const sendingMail = ref(false)
// 会议附件自动带出（MailComposeDialog 附件区初始值；用户可在弹窗里裁剪/临时新增）
const mailAttachments = ref([])

/* 与后端 _build_meeting_variables 对齐的日期格式化（preview=实发） */
const fmtBackendDateTime = (v) => {
  const d = toDate(v)
  return d && !isNaN(d.getTime())
    ? `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`
    : ''
}
const fmtBackendDate = (v) => {
  const d = toDate(v)
  return d && !isNaN(d.getTime()) ? `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}` : ''
}

const fmtFullDateTime = (v) => {
  const d = toDate(v)
  return d && !isNaN(d.getTime())
    ? `${d.getFullYear()}年${pad(d.getMonth() + 1)}月${pad(d.getDate())}日 ${pad(d.getHours())}:${pad(d.getMinutes())}`
    : '—'
}
const fmtEndTimeHM = (v) => {
  const d = toDate(v)
  return d && !isNaN(d.getTime()) ? `${pad(d.getHours())}:${pad(d.getMinutes())}` : '—'
}

/* 会议通知邮件模板（Markdown，后端统一转 HTML + 签名）
   称呼由后端装配器统一渲染（recipient_name），正文不再自带，避免双称呼 */
const buildNoticeBody = (m) => {
  const names = (m.attendees || []).map((a) => a.name).filter(Boolean)
  const agendaList = (m.agendas || []).length
    ? (m.agendas || [])
        .map((a, i) => {
          let s = `### ${i + 1}. ${a.topic || '（待补充）'}`
          if (a.background && String(a.background).trim()) s += `\n\n> 背景：${a.background}`
          if (a.conclusion && String(a.conclusion).trim()) s += `\n\n> 结论：${a.conclusion}`
          return s
        })
        .join('\n\n')
    : '（待补充）'
  return [
    `兹定于 **${fmtFullDateTime(m.start_time)}** 召开「**${m.title}**」会议，敬请拨冗参加。`,
    '',
    '## 会议信息',
    `- **时间**：${fmtFullDateTime(m.start_time)} ~ ${fmtEndTimeHM(m.end_time)}`,
    `- **地点/方式**：${m.location || '—'}`,
    `- **组织者**：${m.host || '—'}`,
    `- **召集人**：${m.convener || '—'}`,
    `- **记录人**：${m.recorder || '—'}`,
    `- **参会人**：${names.join('、') || '—'}`,
    `- **缺席**：${m.absentees || '（无）'}`,
    `- **会议类型**：${typeText(m.meeting_type)}`,
    '',
    '## 会议议题',
    agendaList,
    m.attendee_notes ? `\n> 参会注意点：${m.attendee_notes}` : '',
    '',
    '请准时参会，如有冲突请提前告知。谢谢！',
  ]
    .filter(Boolean)
    .join('\n')
}

/* 会议纪要邮件模板（Markdown，后端统一转 HTML + 签名）
   称呼由后端装配器统一渲染，正文不再自带，避免双称呼 */
const buildMinutesBody = (m) => {
  const names = (m.attendees || []).map((a) => a.name).filter(Boolean)
  const agendaBlock = (m.agendas || []).length
    ? (m.agendas || [])
        .map((a, i) => {
          let s = `### ${i + 1}. ${a.topic || '（待补充）'}`
          if (a.background && String(a.background).trim()) s += `\n\n> 背景：${a.background}`
          if (a.conclusion && String(a.conclusion).trim()) s += `\n\n> 结论：${a.conclusion}`
          if (a.division && String(a.division).trim()) s += `\n\n> 分工：${a.division}`
          return s
        })
        .join('\n\n')
    : '（待补充）'
  const actionBlock = (m.actions || []).length
    ? (m.actions || [])
        .map((a) => {
          const box = a.status === 'done' ? 'x' : ' '
          const due = a.due_date ? `（截止 ${a.due_date}）` : ''
          return `- [${box}] **${ownerLabel(a.owner) || '待定'}**：${a.content || '—'}${due}`
        })
        .join('\n')
    : '（无）'
  // 首句不再重复导语已表达的「现将…同步如下」（2026-09-30：导语「现将本次会议纪要同步如下」
  // 与本句「现将会商结论与待办事项同步如下」语义重叠，读起来啰嗦）。
  const lines = [
    `「**${m.title}**」已于 ${fmtFullDateTime(m.start_time)} 召开，会议结论与待办事项如下，请按分工推进。`,
    '',
    '## 一、会议信息',
    `- **时间**：${fmtFullDateTime(m.start_time)} ~ ${fmtEndTimeHM(m.end_time)}`,
    `- **地点/方式**：${m.location || '—'}`,
    `- **组织者**：${m.host || '—'}`,
    `- **记录人**：${m.recorder || '—'}`,
    `- **参会人**：${names.join('、') || '—'}`,
    `- **缺席**：${m.absentees || '（无）'}`,
    '',
    '## 二、议题与结论',
    agendaBlock,
    '',
    '## 三、待办事项',
    actionBlock,
  ]
  // 纪要摘要为空时整章不输出（原先固定渲染「## 四、纪要摘要 / （见各议题结论）」，无信息量）
  if (String(m.summary || '').trim()) lines.push('', '## 四、纪要摘要', String(m.summary).trim())
  if (m.obsidian_path) lines.push('', `> 完整纪要已归档至 Obsidian：${m.obsidian_path}`)
  return lines.filter(Boolean).join('\n')
}

const applyTemplate = () => {
  const m = mailMeeting.value
  if (!m) return
  const names = (m.attendees || []).map((a) => a.name).filter(Boolean)
  if (mailType.value === 'notice') {
    mailSubject.value = `【会议通知】${m.title} · ${formatDateTime(m.start_time)}`
    mailBody.value = buildNoticeBody(m)
    mailVariables.value = {
      meetingTopic: m.title || '',
      meetingTime: fmtBackendDateTime(m.start_time),
      meetingLocation: m.location || '待定',
      host: m.host || '',
    }
  } else {
    mailSubject.value = `【会议纪要】${m.title} · ${formatDateTime(m.start_time)}`
    mailBody.value = buildMinutesBody(m)
    const actionHtml = (m.actions || []).length
      ? '<ul>' + (m.actions || []).map((a) => {
          const due = a.due_date ? `（截止 ${a.due_date}）` : ''
          return `<li><strong>${ownerLabel(a.owner) || '待定'}</strong>：${a.content || '—'}${due}</li>`
        }).join('') + '</ul>'
      : ''
    mailVariables.value = {
      meetingTitle: m.title || '',
      meetingDate: fmtBackendDate(m.start_time),
      attendees: names.join('、') || '待定',
      content: mailBody.value, // preview 用 Markdown 原文；实发时后端转 HTML
      actionItems: actionHtml,
    }
  }
}

const openMailDialog = async (type, meeting = null) => {
  // meeting 传入时（日列表行内按钮）取列表完整对象，必要时按 id 拉详情，确保议题/行动项/附件齐全
  let target = meeting || detailMeeting.value
  if (typeof target === 'number' || (target && target.id && !target.attendees)) {
    target = await meetingApi.getMeeting(typeof target === 'number' ? target : target.id)
  }
  if (!target) return
  mailMeeting.value = target
  mailType.value = type
  // 默认收件人 = 参会人姓名（去重），StaffSelect 会自动匹配邮箱
  const names = (target.attendees || []).map((a) => a.name).filter(Boolean)
  const seen = new Set()
  mailTo.value = names.filter((n) => {
    if (seen.has(n)) return false
    seen.add(n)
    return true
  })
  mailCcList.value = []
  // 自动关联会议附件（后端 send_mail 缺省也是全带，双保险一致）
  mailAttachments.value = (target.attachments || []).map((a) => ({
    name: a.name,
    size: a.size,
    from_meeting: true,
  }))
  applyTemplate()
  mailVisible.value = true
}

const onComposeSend = async (payload) => {
  const m = mailMeeting.value
  if (!m) throw new Error('会议信息不存在')
  const to = (payload.to || []).filter(Boolean)
  const cc = (payload.cc || []).filter(Boolean)
  const body = (payload.body || '').trim()
  if (!to.length) throw new Error('请选择收件人')
  if (!body) throw new Error('请输入邮件正文')
  // 称呼个性化：收件人里的姓名（非邮箱）透传后端装配器出「X 您好」，纯邮箱降级「各位同事」
  const nameOnly = to
    .map((s) => (/@/.test(s) ? '' : String(s).trim()))
    .filter(Boolean)
  return meetingApi.sendMeetingMail(m.id, {
    to,
    cc: cc.length ? cc : null,
    subject: payload.subject || '',
    body,
    mail_type: mailType.value === 'notice' ? 'meeting_notice' : 'meeting_minutes',
    recipient_names: nameOnly.length ? nameOnly : null,
    // 邮件弹窗附件管理结果：会议附件裁剪 + 本地临时新增（后端按 from_meeting 拆分）
    attachments: Array.isArray(payload.attachments) ? payload.attachments : null,
  })
}

/* ── 会议附件（登记弹窗内管理；保存后落库，取消不变更）── */
const formExistingAtts = ref([])   // 已在会议附件库的（编辑态展示）
const formOriginalAtts = ref([])   // 打开弹窗时的附件快照（撤销删除时回滚用）
const formStagedFiles = ref([])   // 待上传的本地文件（保存后逐个上传）
const formPendingDelete = ref([]) // 待删除的附件名（保存后逐个删除）
const attFileInput = ref(null)

const fmtAttSize = (bytes) => {
  const n = Number(bytes) || 0
  if (n < 1024) return `${n}B`
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)}KB`
  return `${(n / 1024 / 1024).toFixed(2)}MB`
}

const pickAttFiles = () => {
  if (attFileInput.value) attFileInput.value.click()
}

const onAttFilesPicked = (e) => {
  const files = Array.from(e.target.files || [])
  if (!files.length) return
  files.forEach((file) => {
    // 同名替换语义：库内同名 → 标记删除旧文件；本地已暂存同名 → 覆盖
    const idx = formStagedFiles.value.findIndex((f) => f.name === file.name)
    if (idx >= 0) formStagedFiles.value.splice(idx, 1)
    if (formExistingAtts.value.some((a) => a.name === file.name)) {
      markDeleteAttachment({ name: file.name }, true)
    }
    formStagedFiles.value.push(file)
  })
  e.target.value = ''
}

const markDeleteAttachment = (a, silent = false) => {
  if (!formPendingDelete.value.includes(a.name)) formPendingDelete.value.push(a.name)
  formExistingAtts.value = formExistingAtts.value.filter((it) => it.name !== a.name)
  if (!silent) ElMessage.info(`「${a.name}」将在保存后删除`)
}

const undoDeleteAttachment = (name) => {
  formPendingDelete.value = formPendingDelete.value.filter((n) => n !== name)
  const att = formOriginalAtts.value.find((a) => a.name === name)
  formExistingAtts.value.push(att || { name, size: 0, uploaded_at: '' })
}

const removeStagedFile = (name) => {
  formStagedFiles.value = formStagedFiles.value.filter((f) => f.name !== name)
}

/** 附件下载统一走 downloadWithAuth（JWT；禁裸 URL） */
const downloadMeetingAtt = async (meetingId, a) => {
  if (!meetingId) return
  try {
    await downloadWithAuth(meetingApi.attachmentDownloadUrl(meetingId, a.name), a.name)
  } catch (e) {
    ElMessage.error(e?.message || '附件下载失败')
  }
}
const downloadAttFromDetail = (a) => downloadMeetingAtt(detailMeeting.value?.id, a)
const downloadAttFromForm = (a) => downloadMeetingAtt(form.id, a)

/** 保存成功后应用附件变更：先删后传，部分失败只提示不阻断会议保存 */
const applyAttachmentChanges = async (meetingId) => {
  let failed = []
  for (const name of formPendingDelete.value) {
    try {
      await meetingApi.deleteAttachment(meetingId, name)
    } catch (e) {
      failed.push(`删除「${name}」`)
    }
  }
  for (const f of formStagedFiles.value) {
    try {
      const res = await meetingApi.uploadAttachment(meetingId, f)
      if (res?.replaced) ElMessage.info(`同名附件「${f.name}」已替换`)
    } catch (e) {
      failed.push(`上传「${f.name}」`)
    }
  }
  if (failed.length) ElMessage.warning(`会议已保存，但以下附件操作失败：${failed.join('、')}`)
}

/* ── 新增 / 编辑（会议登记） ── */
const defaultForm = {
  id: null,
  title: '',
  meeting_type: '需求讨论',
  status: 'planned',
  start_date: '',
  start_hm: '',
  end_date: '',
  end_hm: '',
  duration: 60,
  host: currentUser,
  convener: '',
  recorder: '',
  absentees: '',
  location: '',
  attendee_notes: '',
  related_req_id: '',
  related_ticket_no: '',
  obsidian_path: '',
  domain_code: '',
}
const form = reactive({ ...defaultForm })

// 会议弹窗内改会议类型 → 模板下拉联动刷新
watch(
  () => form.meeting_type,
  () => {
    if (dialogVisible.value) loadFormTemplates()
  }
)


/* 时间手输：宽容归一化 —— 9 / 9点 / 9点半 / 930 / 1430 / 9:30 → HH:mm；
   归一不了的原样返回，交给校验红字提示 */
const HM_RE = /^([01]?\d|2[0-3]):[0-5]\d$/
const normalizeHm = (v) => {
  const orig = String(v || '').trim()
  if (!orig) return ''
  if (HM_RE.test(orig)) return orig
  // 去「点/时」、全角冒号/小数点当分隔符、「半」= 30 分，仅保留数字
  let s = orig.replace(/半/g, '30').replace(/[点时]/g, '').replace(/[:：.．]/g, '').replace(/\s/g, '')
  if (/^\d{1,4}$/.test(s)) {
    if (s.length <= 2) {
      const h = parseInt(s, 10)
      if (h <= 23) return `${String(h).padStart(2, '0')}:00` // 9 / 09 / 21 → 整点
    } else {
      const m = s.match(/^(\d{1,2})([0-5]\d)$/)
      if (m) {
        const h = parseInt(m[1], 10)
        if (h <= 23) return `${String(h).padStart(2, '0')}:${m[2]}` // 930 → 09:30，1430 → 14:30
      }
    }
  }
  return orig
}
const validateHm = (required) => (rule, value, callback) => {
  const v = normalizeHm(value)
  if (!v) return required ? callback(new Error('请输入时间')) : callback()
  if (!HM_RE.test(v)) return callback(new Error('时间格式不对，可输 9 / 9点 / 930 / 1430 / 9:30'))
  callback()
}

const rules = {
  title: [{ required: true, message: '请输入会议主题', trigger: 'blur' }],
  meeting_type: [{ required: true, message: '请选择会议类型', trigger: 'change' }],
  status: [{ required: true, message: '请选择状态', trigger: 'change' }],
  start_date: [{ required: true, message: '请选择开始日期', trigger: 'change' }],
  start_hm: [{ validator: validateHm(true), trigger: 'blur' }],
  end_hm: [{ validator: validateHm(false), trigger: 'blur' }],
  host: [{ required: true, message: '请输入组织者', trigger: 'blur' }],
  domain_code: [{ required: true, message: '请选择业务领域', trigger: 'change' }],
}

const generateMeetingId = () => {
  const d = formatLocal(new Date()).slice(0, 10).replace(/-/g, '')
  const r = Math.floor(Math.random() * 1000).toString().padStart(3, '0')
  return `MEET-${d}-${r}`
}

const handleAdd = () => {
  isEdit.value = false
  Object.assign(form, { ...defaultForm, host: currentUser, meeting_id: generateMeetingId() })
  attendeeChips.value = []
  formAgendas.value = []
  formTemplates.value = []
  tplPick.value = ''
  // 附件区清空（新建会议无既有附件，保存后统一上传）
  formExistingAtts.value = []
  formOriginalAtts.value = []
  formStagedFiles.value = []
  formPendingDelete.value = []
  dialogVisible.value = true
  loadFormTemplates()
}

const handleEdit = (row) => {
  isEdit.value = true
  const st = row.start_time ? formatLocal(row.start_time) : ''
  const et = row.end_time ? formatLocal(row.end_time) : ''
  Object.assign(form, {
    id: row.id,
    title: row.title || '',
    meeting_type: row.meeting_type || '其他',
    status: row.status || 'planned',
    start_date: st.slice(0, 10),
    start_hm: st.slice(11, 16),
    end_date: et.slice(0, 10),
    end_hm: et.slice(11, 16),
    duration: 60,
    host: row.host || currentUser,
    convener: row.convener || '',
    recorder: row.recorder || '',
    absentees: row.absentees || '',
    location: row.location || '',
    attendee_notes: row.attendee_notes || '',
    related_req_id: row.related_req_id || '',
    related_ticket_no: row.related_ticket_no || '',
    obsidian_path: row.obsidian_path || '',
  })
  if (st && et) {
    const s = toDate(st)
    const e = toDate(et)
    if (!isNaN(s) && !isNaN(e)) form.duration = Math.max(5, Math.round((e - s) / 60000))
  }
  attendeeChips.value = (row.attendees || []).map((a) => a.name).filter(Boolean)
  formAgendas.value = (row.agendas || []).map((a, i) => ({ seq: i + 1, topic: a.topic || '', conclusion: a.conclusion || '', division: '', background: a.background || '' }))
  // 附件区：带出既有附件（列表/详情均已解析为数组），快照留作撤销删除回滚
  formOriginalAtts.value = Array.isArray(row.attachments) ? [...row.attachments] : []
  formExistingAtts.value = [...formOriginalAtts.value]
  formStagedFiles.value = []
  formPendingDelete.value = []
  dialogVisible.value = true
  loadFormTemplates()
}

const handleSubmit = () => {
  formRef.value.validate(async (valid) => {
    if (!valid) return
    const startDate = form.start_date || formatLocal(new Date()).slice(0, 10)
    const startHm = normalizeHm(form.start_hm)
    const start = toDate(`${startDate} ${startHm || '00:00'}`)
    if (!start || isNaN(start) || !HM_RE.test(startHm)) {
      ElMessage.error('开始时间无效，请按 HH:mm 填写')
      return
    }
    // 结束时间规则：填了结束日期或时间 → 结束日期(默认开始日期) + 结束时间(默认开始时刻对齐)；
    // 全部留空 → 按「时长(分钟)」从开始推算
    let end
    if (form.end_date || form.end_hm) {
      const endDate = form.end_date || startDate
      const endHm = normalizeHm(form.end_hm) || startHm
      end = toDate(`${endDate} ${endHm}`)
    } else {
      end = new Date(start.getTime() + form.duration * 60000)
    }
    if (!end || isNaN(end)) {
      ElMessage.error('结束时间无效，请按 HH:mm 填写')
      return
    }
    if (end < start) {
      ElMessage.error('结束时间早于开始时间，请检查日期与时间')
      return
    }
    const payload = {
      meeting_id: form.meeting_id,
      title: form.title,
      meeting_type: form.meeting_type,
      status: form.status,
      start_time: formatLocal(start),
      end_time: formatLocal(end),
      location: form.location || null,
      host: form.host,
      convener: form.convener || null,
      recorder: form.recorder || null,
      absentees: form.absentees || null,
      attendee_notes: form.attendee_notes || null,
      related_req_id: form.related_req_id || null,
      related_ticket_no: form.related_ticket_no || null,
      obsidian_path: form.obsidian_path || null,
      domain_code: form.domain_code || null,
      attendees: attendeeChips.value
        .filter((n) => n.trim())
        .map((n) => ({ name: n.trim(), is_required: 1 })),
    }
    // 议题：结构化按项提交（含结论），编辑态覆盖既有议题
    payload.agendas = formAgendas.value
      .filter((a) => (a.topic || '').trim())
      .map((a, i) => ({
        seq: i + 1,
        topic: a.topic.trim(),
        conclusion: (a.conclusion || '').trim() || null,
        division: '',
      }))
    try {
      if (isEdit.value) {
        await meetingApi.updateMeeting(form.id, payload)
        ElMessage.success('更新成功')
        await applyAttachmentChanges(form.id)
      } else {
        const created = await meetingApi.createMeeting(payload)
        ElMessage.success('创建成功')
        // 新建会议：先建会再传附件（同一会议主键落盘，保证数据一致）
        if (created?.id && (formStagedFiles.value.length || formPendingDelete.value.length)) {
          await applyAttachmentChanges(created.id)
        }
      }
      dialogVisible.value = false
      loadMeetings()
    } catch (e) {
      ElMessage.error(e?.response?.data?.message || '操作失败')
    }
  })
}

onMounted(async () => {
  await Promise.all([loadMeetings(), loadMeetingTypeOptions()])
  // 深链：?actionId= 定位会议行动项
  const actionId = route.query.actionId
  if (actionId) {
    for (const m of meetings.value) {
      const found = (m.actions || []).find((a) => String(a.id) === String(actionId))
      if (found) {
        await openDetail(m.id)
        break
      }
    }
  }
})
</script>

<style scoped>
.meeting-view {
  padding: 22px 28px 40px;
  max-width: 1600px;
}

/* ── 会议附件 ── */
.att-edit {
  width: 100%;
}
.att-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 8px;
}
.att-link {
  cursor: pointer;
}
.att-link:hover {
  text-decoration: underline;
}
.att-actions {
  display: flex;
  align-items: center;
  gap: 10px;
}
.att-hint {
  font-size: 11px;
  color: var(--text-muted);
  line-height: 1.5;
}
.att-view-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.att-view-item {
  display: flex;
  align-items: center;
  gap: 10px;
}
.att-meta {
  font-size: 12px;
  color: var(--text-muted);
}

.page-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 18px;
}
.page-title {
  font-size: 20px;
  font-weight: 700;
  color: var(--text-primary);
}
.page-crumb {
  font-size: 12.5px;
  color: var(--text-muted);
  margin-top: 2px;
}
.page-actions {
  display: flex;
  gap: 10px;
  align-items: center;
}
.head-search {
  width: 220px;
}
.search-ico {
  font-size: 13px;
}

.kpi-strip {
  margin-bottom: 18px;
}
.kpi-card {
  padding: 20px 16px !important;
  text-align: center;
}
.kpi-num {
  font-size: 34px;
  font-weight: 800;
  font-family: var(--font-mono);
  line-height: 1.1;
  letter-spacing: -1.5px;
  color: var(--text-primary);
}
.kpi-num.blue {
  color: var(--accent);
}
.kpi-num.amber {
  color: var(--warning);
}
.kpi-num.green {
  color: var(--success);
}
.kpi-label {
  font-size: 12.5px;
  color: var(--text-secondary);
  margin-top: 6px;
}

.view-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 18px;
}
.view-tabs {
  display: inline-flex;
  background: var(--border-subtle);
  border-radius: 11px;
  padding: 4px;
  gap: 2px;
}
.view-tab {
  padding: 7px 16px;
  border-radius: 8px;
  font-size: 13px;
  font-weight: 600;
  color: var(--text-secondary);
  cursor: pointer;
  border: none;
  background: transparent;
  transition: all var(--transition-fast);
}
.view-tab.active {
  background: var(--surface);
  color: var(--accent);
  box-shadow: var(--shadow-card);
}
.view-hint {
  font-size: 13px;
  color: var(--text-secondary);
}
.view-hint b {
  color: var(--accent);
}

.card-title {
  font-size: 16px;
  font-weight: 700;
  color: var(--text-primary);
}
.card-sub {
  font-size: 12.5px;
  color: var(--text-muted);
  margin-top: 3px;
}
.card-body {
  padding: 16px 20px 20px;
}
.btn-sm {
  height: 30px;
  padding: 0 12px;
  font-size: 12px;
}
.span-12 {
  grid-column: span 12;
}

/* 月历 */
.cal-card {
  grid-column: span 8;
}
.cal-nav {
  display: flex;
  gap: 6px;
}
.cal-grid {
  display: grid;
  grid-template-columns: repeat(7, 1fr);
  gap: 8px;
  padding: 18px 20px 22px;
}
.cal-dow {
  text-align: center;
  font-size: 12px;
  font-weight: 600;
  color: var(--text-muted);
  padding: 4px 0;
}
.cal-cell {
  min-height: 84px;
  border-radius: 10px;
  border: 1px solid var(--border-subtle);
  background: #fcfdff;
  padding: 8px;
  cursor: pointer;
  transition: all var(--transition-fast);
  position: relative;
  overflow: hidden;
}
.cal-cell:hover {
  border-color: var(--accent);
  background: var(--accent-soft);
}
.cal-cell.other {
  background: transparent;
  opacity: 0.42;
}
.cal-cell.today {
  border-color: var(--accent);
  box-shadow: 0 0 0 3px var(--accent-soft);
}
.cal-cell.selected {
  border-color: var(--accent);
  background: var(--accent-soft);
  box-shadow: inset 0 0 0 1px var(--accent);
}
.cal-cell.selected .cal-day {
  color: var(--accent);
  font-weight: 800;
}
.sed-actions {
  margin-top: 8px;
  display: flex;
  justify-content: flex-end;
}
.cal-day {
  font-size: 13px;
  font-weight: 700;
  color: var(--text-primary);
}
.cal-cell.today .cal-day {
  color: var(--accent);
}
.cal-dots {
  display: flex;
  flex-wrap: wrap;
  gap: 3px;
  margin-top: 4px;
}
.cal-dot {
  display: inline-block;
  width: 7px;
  height: 7px;
  border-radius: 50%;
}
.cal-dot.blue {
  background: var(--accent);
}
.cal-dot.green {
  background: var(--success);
}
.cal-dot.amber {
  background: var(--warning);
}
.cal-dot.red {
  background: var(--danger);
}
.cal-dot.gray {
  background: var(--text-muted);
}
.cal-meta {
  font-size: 10px;
  color: var(--text-muted);
  margin-top: 4px;
  line-height: 1.3;
}

.today-card,
.up-card,
.sediment-card,
.month-card {
  grid-column: span 4;
}
.today-list,
.up-list,
.sediment-list,
.month-stats {
  display: flex;
  flex-direction: column;
}
.mt-row {
  display: flex;
  gap: 14px;
  padding: 12px 4px;
  border-bottom: 1px solid var(--border-subtle);
  cursor: pointer;
  transition: background var(--transition-fast);
}
.mt-row:last-child {
  border-bottom: none;
}
.mt-row:hover {
  background: var(--accent-soft);
}
.mt-time {
  width: 56px;
  flex-shrink: 0;
  text-align: center;
}
.mt-hour {
  font-size: 15px;
  font-weight: 800;
  font-family: var(--font-mono);
  color: var(--text-primary);
}
.mt-dur {
  font-size: 10.5px;
  color: var(--text-muted);
  margin-top: 3px;
}
.mt-line {
  width: 2px;
  border-radius: 2px;
  background: var(--accent);
  flex-shrink: 0;
  margin-top: 3px;
}
.mt-line.amber {
  background: var(--warning);
}
.mt-line.green {
  background: var(--success);
}
.mt-body {
  flex: 1;
  min-width: 0;
}
.mt-title {
  font-size: 14px;
  font-weight: 700;
  color: var(--text-primary);
}
.mt-info {
  font-size: 12px;
  color: var(--text-secondary);
  margin-top: 4px;
  display: flex;
  gap: 14px;
  flex-wrap: wrap;
}
.mt-tag {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: 11px;
  font-weight: 600;
  padding: 2px 9px;
  border-radius: 20px;
  background: var(--accent-soft);
  color: var(--accent);
  margin-top: 6px;
}
.mt-actions {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-top: 8px;
  flex-wrap: wrap;
}
.mt-act {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  padding: 3px 8px;
  border: 1px solid var(--border);
  border-radius: 6px;
  background: var(--surface);
  color: var(--text-secondary);
  font-size: 11px;
  font-weight: 600;
  line-height: 1.4;
  cursor: pointer;
  transition: all var(--transition-fast);
}
.mt-act:hover {
  border-color: var(--accent);
  color: var(--accent);
  background: var(--accent-soft);
}
.mt-act-status.is-planned {
  color: var(--warning);
  border-color: var(--warning);
}
.mt-act-status.is-held {
  color: var(--success);
  border-color: var(--success);
}
.empty-hint {
  font-size: 12.5px;
  color: var(--text-muted);
  padding: 8px 4px;
}
.up-item {
  font-size: 13px;
  color: var(--text-secondary);
  padding: 8px 4px;
  border-bottom: 1px dashed var(--border);
  cursor: pointer;
}
.up-item:hover {
  color: var(--accent);
}
.up-item:last-of-type {
  border-bottom: none;
}
.up-date {
  color: var(--accent);
  font-family: var(--font-mono);
  margin-right: 4px;
}
.up-tip {
  font-size: 12px;
  color: var(--text-muted);
  margin-top: 6px;
}
.sediment-card .card-header {
  align-items: center;
}
.card-badge {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 22px;
  height: 22px;
  padding: 0 7px;
  border-radius: 11px;
  background: var(--danger, #d9544d);
  color: #fff;
  font-size: 12px;
  font-weight: 700;
  font-family: var(--font-mono);
  margin-left: auto;
}
.sed-item {
  padding: 9px 4px;
  border-bottom: 1px dashed var(--border);
  cursor: pointer;
  transition: color var(--transition-fast);
}
.sed-item:hover {
  color: var(--accent);
}
.sed-item:last-of-type {
  border-bottom: none;
}
.sed-title {
  font-size: 13px;
  font-weight: 600;
  color: var(--text-primary);
  margin-bottom: 3px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.sed-meta {
  display: flex;
  align-items: center;
  gap: 10px;
  font-size: 11.5px;
  color: var(--text-muted);
  font-family: var(--font-mono);
}
.sed-flag {
  color: var(--warning);
  font-weight: 600;
  font-family: inherit;
}
.month-stats {
  display: grid;
  grid-template-columns: 1fr 1fr 1fr;
  gap: 12px;
}
.mini-stat {
  display: flex;
  flex-direction: column;
  gap: 3px;
  padding: 14px 12px;
  border-radius: 12px;
  background: var(--border-subtle);
}
.mini-num {
  font-size: 24px;
  font-weight: 800;
  font-family: var(--font-mono);
  line-height: 1;
}
.mini-lab {
  font-size: 12px;
  color: var(--text-secondary);
}

.list-head {
  padding: 18px 20px;
}
.list-filters {
  display: flex;
  gap: 8px;
}
.mt-pagination {
  margin-top: 16px;
  justify-content: flex-end;
}

/* 抽屉纪要编辑器 */
.dw-body {
  padding: 4px 4px 8px;
}
.dw-section {
  margin-bottom: 22px;
  border: 1px solid var(--border-subtle);
  border-radius: 12px;
  padding: 14px 16px;
  background: var(--surface);
}
.pm-section-title {
  font-size: 15px;
  font-weight: 700;
  color: var(--text-primary);
  margin-bottom: 12px;
  display: flex;
  align-items: center;
  gap: 8px;
}
.pm-section-title .sec-act {
  margin-left: auto;
  font-weight: 600;
}
.pm-section-title .sec-sub {
  font-size: 11.5px;
  font-weight: 400;
  color: var(--text-muted);
}
.info-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 12px 18px;
}
.info-item {
  display: flex;
  flex-direction: column;
  gap: 3px;
}
.info-item.info-span2 {
  grid-column: span 2;
}
.info-k {
  font-size: 11.5px;
  color: var(--text-muted);
}
.info-v {
  font-size: 13.5px;
  font-weight: 600;
  color: var(--text-primary);
  word-break: break-all;
}
.note-text {
  font-weight: 400;
  line-height: 1.55;
  white-space: pre-wrap;
}

.ag-card,
.act-card {
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 12px;
  margin-bottom: 12px;
  background: var(--bg-soft, #f7f9fc);
}
.ag-head,
.act-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 8px;
}
.act-head-ops {
  display: flex;
  align-items: center;
  gap: 8px;
}
.ag-idx,
.act-idx {
  font-size: 12.5px;
  font-weight: 700;
  color: var(--accent);
}
.ag-edit-list {
  width: 100%;
}
.ag-input,
.act-input {
  width: 100%;
  margin-bottom: 10px;
}
.ag-row {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 10px;
}
.ag-label {
  display: block;
  font-size: 11px;
  color: var(--text-muted);
  margin-bottom: 4px;
}
.act-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 10px;
  margin-top: 10px;
}
.act-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-top: 12px;
  flex-wrap: wrap;
  gap: 8px;
}
.act-ops {
  display: flex;
  gap: 8px;
  align-items: center;
}
.memo-path {
  display: flex;
  align-items: center;
  gap: 8px;
  background: var(--accent-soft);
  border-radius: 8px;
  padding: 8px 10px;
  flex-wrap: wrap;
}
.memo-alert {
  font-size: 12.5px;
  color: var(--warning);
  background: color-mix(in srgb, var(--warning) 12%, transparent);
  border-radius: 8px;
  padding: 8px 10px;
  margin-bottom: 10px;
  line-height: 1.5;
}
.memo-ico {
  font-size: 14px;
}
.memo-code {
  font-family: var(--font-mono);
  font-size: 12px;
  color: var(--text-primary);
  word-break: break-all;
  flex: 1;
  min-width: 200px;
}

/* 弹层 chip 多选 */
.chip-input {
  width: 100%;
}
.chip-input :deep(.el-select) {
  width: 100%;
}
.chip-input :deep(.el-select__tags) {
  flex-wrap: wrap;
}
.attendee-extra {
  margin-top: 4px;
  text-align: right;
}

/* 邮件弹窗 */
.mail-body {
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.mail-row {
  display: flex;
  align-items: flex-start;
  gap: 10px;
}
.mail-label {
  width: 56px;
  flex-shrink: 0;
  font-size: 13px;
  font-weight: 600;
  color: var(--text-secondary);
  padding-top: 6px;
}
.mail-recipients {
  flex: 1;
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  align-items: center;
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 8px 10px;
  min-height: 40px;
}
.mail-recipients:focus-within {
  border-color: var(--accent);
  box-shadow: 0 0 0 3px var(--accent-soft);
}
.recp-chip {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: 12px;
  font-weight: 600;
  padding: 4px 9px;
  border-radius: 8px;
  background: var(--accent-soft);
  color: var(--accent);
}
.recp-chip.miss {
  background: color-mix(in srgb, var(--danger, #d9544d) 12%, transparent);
  color: var(--danger, #d9544d);
}
.recp-name {
  font-weight: 700;
}
.recp-mail {
  font-family: var(--font-mono);
  font-size: 11px;
  font-weight: 400;
  opacity: 0.85;
}
.recp-mail.unres {
  font-style: italic;
}
.recp-x {
  cursor: pointer;
  opacity: 0.7;
  font-size: 13px;
  margin-left: 2px;
}
.recp-x:hover {
  opacity: 1;
}
.recp-input {
  border: none;
  outline: none;
  flex: 1;
  font-size: 13px;
  min-width: 120px;
  background: transparent;
}
.mail-tpl-row {
  align-items: center;
}
.mail-tpl-actions {
  flex: 1;
  display: flex;
  align-items: center;
  gap: 8px;
}
.mail-tpl-hint {
  font-size: 12.5px;
  color: var(--text-muted);
}
.mail-textarea {
  width: 100%;
}
.mail-textarea :deep(.el-textarea__inner) {
  font-family: var(--font-mono);
  font-size: 12.5px;
  line-height: 1.6;
  white-space: pre;
}
.mail-tip {
  font-size: 11.5px;
  color: var(--text-muted);
  line-height: 1.5;
}

/* ── 时间手输提示 ── */
.attendee-row {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  width: 100%;
}
.attendee-row .attendee-select {
  flex: 1;
  min-width: 0;
}
.attendee-row .attendee-tpl {
  width: 180px;
  flex: none;
}
.tpl-member-picker {
  flex: 1;
  min-width: 200px;
}

.time-hint {
  font-size: 12px;
  color: var(--text-muted);
  line-height: 1.6;
  margin: -6px 0 10px 100px;
}

/* ── 多天会议标注 ── */
.mt-tag.multi {
  background: var(--violet-soft);
  color: var(--violet);
  margin-right: 6px;
}

/* ── 会议类型色（字典表 color → 语义令牌） ── */
.mt-tag.blue {
  background: var(--accent-soft);
  color: var(--accent);
}
.mt-tag.green {
  background: var(--success-soft);
  color: var(--success);
}
.mt-tag.amber {
  background: var(--warning-soft);
  color: var(--warning);
}
.mt-tag.red {
  background: var(--danger-soft);
  color: var(--danger);
}
.mt-tag.gray {
  background: var(--border-subtle);
  color: var(--text-secondary);
}
.mt-tag.purple {
  background: var(--violet-soft);
  color: var(--violet);
}

/* ── 会议类型管理弹窗 ── */
.type-add-bar {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 10px 12px;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  background: var(--border-subtle);
  margin-bottom: 12px;
}
.type-color-dot {
  display: inline-block;
  width: 10px;
  height: 10px;
  border-radius: 50%;
  margin-right: 6px;
  vertical-align: middle;
}
.type-color-dot.dot-amber {
  background: var(--warning);
}
.type-color-dot.dot-red {
  background: var(--danger);
}
.type-color-dot.dot-blue {
  background: var(--accent);
}
.type-color-dot.dot-green {
  background: var(--success);
}
.type-color-dot.dot-purple {
  background: var(--violet);
}
.type-color-dot.dot-gray {
  background: var(--text-muted);
}
.type-mgr-tip {
  font-size: 12px;
  color: var(--text-muted);
  line-height: 1.6;
  margin-top: 10px;
}
</style>
