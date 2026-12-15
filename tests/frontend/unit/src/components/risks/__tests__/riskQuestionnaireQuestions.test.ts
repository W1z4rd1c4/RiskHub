import { describe, expect, it } from 'vitest';

import { getRiskOwnerReassessmentTemplate } from '@/components/risks/riskQuestionnaireQuestions';

describe('risk owner reassessment templates', () => {
    it.each(['v1', 'v2'])('keeps the optional answer keys and required mitigation field in %s', version => {
        const questions = getRiskOwnerReassessmentTemplate(version).flatMap(section => section.questions);
        const optional = questions.filter(question => !question.required);
        expect(optional.map(question => question.key)).toEqual([
            'risk_assessment.q2_new_triggers',
            'risk_assessment.q3_recent_incidents',
            'risk_assessment.q5_control_gaps',
            'risk_assessment.q6_kri_changes',
            'risk_assessment.q7_kri_breaches',
            'risk_assessment.q10_support_needed',
        ]);
        expect(optional.every(question => question.type === 'textarea')).toBe(true);
        expect(questions).toContainEqual({ key: 'risk_assessment.q9_mitigation_actions', type: 'textarea', required: true });
    });
});
