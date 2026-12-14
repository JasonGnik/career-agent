def test_review_ids_keeps_every_current_reviewable_pick_once_in_ranked_order():
    from career_agent.pick_order import review_ids

    ranked_ids = [42, 8, 17, 42, 91, 3, 55, 6, 20]
    cards = iter([
        {'finder_id': 20, 'status': 'ready', 'fit': 'high', 'score': 100},
        {'finder_id': 8, 'status': 'submitted'},
        {'finder_id': 17, 'status': 'ready'},
        {'finder_id': 7, 'status': 'ready'},
        {'finder_id': 3, 'status': 'needs_you'},
        {'finder_id': 91, 'status': 'rejected'},
        {'finder_id': 42, 'status': 'needs_you', 'fit': 'low', 'score': 0,
         'experience': 'insufficient', 'judge': 'reject'},
        {'finder_id': 6, 'status': 'pending'},
        {'finder_id': 12, 'status': 'needs_you'},
        {'finder_id': 17, 'status': 'ready'},
    ])

    assert list(review_ids(ranked_ids, cards)) == [42, 17, 3, 20]
