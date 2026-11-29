<template>
  <div class="app-shell">
    <aside class="app-side">
      <h1 class="app-title">信贷审批协作台</h1>
      <nav class="nav-list">
        <RouterLink v-for="item in navItems" :key="item.path" :to="item.path" class="nav-item">
          {{ item.label }}
        </RouterLink>
      </nav>
    </aside>
    <main class="app-main">
      <header class="app-head">
        <span class="head-desc">客户经理、风控专员和审批主管协同受理贷款申请、执行风险评估、多层审批放款并跟踪贷后管理。</span>
        <span class="head-user">当前值班：应用开发组</span>
      </header>
      <RouterView />
    </main>
  </div>
</template>

<script setup lang="ts">
const navItems = [{ label: "运营概览", path: "/" }, { label: "贷款申请", path: "/application" }, { label: "风险评估", path: "/risk_assess" }, { label: "审批流程", path: "/approval" }, { label: "合同签订", path: "/contract" }, { label: "放款管理", path: "/disburse" }, { label: "银行指令台账", path: "/bank_message" }, { label: "还款记录", path: "/repayment" }, { label: "催收管理", path: "/collection" }, { label: "抵押物管理", path: "/collateral" }, { label: "客户档案", path: "/customer_profile" }, { label: "授信额度", path: "/credit_line" }, { label: "贷后检查", path: "/review_report" }, { label: "费用管理", path: "/fee_mgmt" }, { label: "担保管理", path: "/guarantee" }, { label: "渠道管理", path: "/channel_mgmt" }, { label: "产品配置", path: "/product" }, { label: "提前还款", path: "/early_settle" }, { label: "罚息管理", path: "/overdue_penalty" }, { label: "黑名单管理", path: "/blacklist" }, { label: "报表统计", path: "/report" }, { label: "内审稽核", path: "/internal_audit" }]
</script>
