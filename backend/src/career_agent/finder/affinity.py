"""Compare work across families without changing the phrases that classify postings."""
from functools import cache
from typing import Literal, NamedTuple

from .rule_profile import Families, Family


class Work(NamedTuple):
    audience: Literal['customer', 'internal']
    focus: Literal['technical', 'nontechnical']
    duties: tuple[str, ...]


TAXONOMY: dict[Family, Work] = {
    'forward_deployed_engineer': Work('customer', 'technical', ('solutions', 'integration', 'go_live')),
    'implementation_onboarding': Work('customer', 'technical', ('configuration', 'go_live', 'training')),
    'solutions_technical_consulting': Work('customer', 'technical', ('solutions', 'discovery', 'architecture')),
    'solutions_architect': Work('customer', 'technical', ('architecture', 'solutions', 'integration')),
    'technical_account_manager': Work('customer', 'technical', ('accounts', 'troubleshooting', 'adoption')),
    'customer_success': Work('customer', 'nontechnical', ('adoption', 'renewals', 'accounts', 'customer_care')),
    'customer_support': Work('customer', 'technical', ('troubleshooting', 'tickets', 'customer_care')),
    'sales_engineer': Work('customer', 'technical', ('demos', 'solutions', 'sales')),
    'account_executive': Work('customer', 'nontechnical', ('sales', 'prospecting', 'closing')),
    'sales_development': Work('customer', 'nontechnical', ('prospecting', 'outreach')),
    'account_management': Work('customer', 'nontechnical', ('sales', 'accounts', 'renewals')),
    'sales_leadership': Work('internal', 'nontechnical', ('sales', 'team_management')),
    'product_manager': Work('internal', 'nontechnical', ('requirements', 'roadmap', 'product_planning')),
    'product_operations': Work('internal', 'nontechnical', ('product_planning', 'processes', 'metrics')),
    'project_program_manager': Work('internal', 'nontechnical', ('scheduling', 'budgets', 'stakeholders')),
    'business_operations': Work('internal', 'nontechnical', ('processes', 'reporting', 'planning')),
    'operations_management': Work('internal', 'nontechnical', ('processes', 'budgets', 'team_management')),
    'facilities_workplace': Work('internal', 'nontechnical', ('vendors', 'workplace_services')),
    'supply_chain_logistics': Work('internal', 'nontechnical', ('vendors', 'inventory', 'shipping')),
    'business_analyst': Work('internal', 'nontechnical', ('requirements', 'processes', 'stakeholders')),
    'data_analyst': Work('internal', 'technical', ('sql', 'metrics', 'reporting')),
    'data_engineer': Work('internal', 'technical', ('sql', 'pipelines', 'databases')),
    'data_scientist_ml': Work('internal', 'technical', ('modeling', 'experiments', 'pipelines')),
    'software_engineer_backend': Work('internal', 'technical', ('services', 'apis', 'databases', 'scaling')),
    'software_engineer_frontend': Work('internal', 'technical', ('interfaces', 'web')),
    'software_engineer_fullstack': Work('internal', 'technical', ('web', 'interfaces', 'services', 'apis')),
    'mobile_engineer': Work('internal', 'technical', ('interfaces', 'mobile')),
    'devops_sre': Work('internal', 'technical', ('infrastructure', 'automation', 'scaling')),
    'security_engineer': Work('internal', 'technical', ('infrastructure', 'risk', 'security')),
    'qa_test_engineer': Work('internal', 'technical', ('testing', 'automation')),
    'engineering_manager': Work('internal', 'technical', ('team_management', 'delivery')),
    'technical_writer': Work('internal', 'technical', ('documentation', 'writing')),
    'ux_design': Work('internal', 'nontechnical', ('interfaces', 'user_research')),
    'marketing': Work('internal', 'nontechnical', ('campaigns', 'copywriting', 'outreach')),
    'recruiting_hr': Work('internal', 'nontechnical', ('hiring', 'employee_support')),
    'finance_accounting': Work('internal', 'nontechnical', ('budgets', 'financial_reporting', 'planning')),
    'legal_compliance': Work('internal', 'nontechnical', ('contracts', 'risk')),
    'instructional_design': Work('internal', 'nontechnical', ('courses', 'lessons', 'training')),
    'learning_development_training': Work('internal', 'nontechnical', ('courses', 'training', 'workshops')),
    'curriculum_education_content': Work('internal', 'nontechnical', ('lessons', 'assessments', 'writing')),
    'teaching_instruction': Work('customer', 'nontechnical', ('lessons', 'assessments', 'teaching')),
    'clinical_nursing': Work('customer', 'nontechnical', ('patient_care', 'clinical_workflows')),
    'healthcare_it_informatics': Work('internal', 'technical', ('clinical_workflows', 'configuration', 'training')),
    'healthcare_administration': Work('internal', 'nontechnical', ('clinical_workflows', 'scheduling', 'billing')),
}


def affinity(matches: set[str], preferences: Families) -> dict | None:
    """Prefer shared duties, then use audience and technical focus to distinguish similar roles."""
    best = None
    evidence = None
    sources = sorted(matches & TAXONOMY.keys())
    for nearest in sorted(preferences.wanted) + sorted(preferences.nearby):
        target = TAXONOMY[nearest]
        for family in sources:
            job = TAXONOMY[family]
            duties = sorted(set(job.duties).intersection(target.duties))
            audience = job.audience == target.audience
            technical = job.focus == target.focus
            axes = audience + technical
            tier = 'far' if not duties else 'close' if len(duties) >= 2 and axes == 2 else 'related'
            score = (tier == 'close', len(duties), axes)
            if best is None or score > best:
                best = score
                evidence = {
                    'tier': tier, 'family': family, 'nearest': nearest, 'shared_duties': duties,
                    'same_customer_facing': audience, 'same_technical': technical,
                }
    return evidence


@cache
def close_families(family: Family) -> tuple[Family, ...]:
    """Use the same definition of close work as posting ranking."""
    preferences = Families(wanted=[family])
    return tuple(other for other in TAXONOMY
                 if other != family and affinity({other}, preferences)['tier'] == 'close')
