SELECT t.display_name AS technician, to_char(s.slot, 'HH24:MI') AS slot,
       s.customer_id, s.status, COALESCE(s.visit_id, s.waiting_id) AS booking,
       s.reason
FROM final_schedule AS s
JOIN technicians AS t ON t.technician_id = s.technician_id
WHERE s.service_date = (CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Kolkata')::date + 1
ORDER BY t.display_name, s.slot;
