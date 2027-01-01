<script lang="ts">
  // Налаштування: картки по порядку; кожна — у своєму файлі.
  import { core, isWeb, remote } from "$lib/core.svelte";
  import { inShell, isClient } from "$lib/shell.svelte";
  import About from "$lib/settings/About.svelte";
  import Advanced from "$lib/settings/Advanced.svelte";
  import Alerts from "$lib/settings/Alerts.svelte";
  import ErrandPolicy from "$lib/settings/ErrandPolicy.svelte";
  import AgentChoice from "$lib/settings/AgentChoice.svelte";
  import OpinionMode from "$lib/settings/OpinionMode.svelte";
  import Guide from "$lib/settings/Guide.svelte";
  import Look from "$lib/settings/Look.svelte";
  import Startup from "$lib/settings/Startup.svelte";
  import AdaptCard from "./Adapt.svelte";
  import AgentLinks from "./AgentLinks.svelte";
  import AgentRules from "./AgentRules.svelte";
  import HomeLink from "./HomeLink.svelte";
  import NetAccess from "./NetAccess.svelte";
  import Plugins from "./Plugins.svelte";
  import Profile from "./Profile.svelte";
  import Protect from "./Protect.svelte";
  import PushCard from "./PushCard.svelte";
  import RouterLink from "./RouterLink.svelte";
  import Skills from "./Skills.svelte";
  import ThisDevice from "./ThisDevice.svelte";
  import TgApprove from "./TgApprove.svelte";
  import VoiceCard from "./VoiceCard.svelte";

  let { toast, onrequest, onwizard, ontour }: {
    toast: (ok: boolean, text: string) => void; onrequest: (id: string) => void; onwizard: () => void; ontour: () => void;
  } = $props();
</script>

<Look />
<HomeLink {toast} />
<Protect {toast} />
<RouterLink {toast} />
<VoiceCard {toast} agents={core.features?.agents !== false} />
{#if !remote()}
  <Guide {onwizard} {ontour} />
  <Profile {toast} />
{/if}
{#if isWeb}<ThisDevice {toast} />{#if !inShell}<PushCard {toast} />{/if}{/if}
<AgentRules {toast} />
<Skills {toast} />
{#if !remote()}<AgentLinks {toast} />{/if}
<Plugins {toast} />
<AgentChoice {toast} />
<ErrandPolicy {toast} />
<OpinionMode {toast} />
{#if !remote()}<TgApprove {toast} /><AdaptCard {toast} />{/if}
{#if !isWeb || isClient}
  <Startup />
{/if}
<Alerts {toast} {onrequest} />
{#if !remote()}
  <NetAccess {toast} />
{/if}
{#if !isWeb || isClient}
  <About />
{/if}
{#if !isWeb}
  <Advanced />
{/if}
