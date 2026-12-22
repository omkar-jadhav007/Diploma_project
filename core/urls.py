from django.urls import path

from . import views

urlpatterns = [
    path('', views.home, name='home'),
    path('login', views.login_view, name='login'),
    path('logout', views.logout_view, name='logout'),
    path('register', views.register, name='register'),
    path('register/verify', views.verify_otp, name='verify_otp'),
    path('register/resend', views.resend_otp, name='resend_otp'),

    # forgot password
    path('forgot-password', views.forgot_password, name='forgot_password'),
    path('reset-password', views.reset_password, name='reset_password'),
    path('reset-password/resend', views.reset_resend, name='reset_resend'),

    # face recognition / admin images
    path('api/admin_faces', views.get_admin_faces, name='get_admin_faces'),
    path('admin/setup_face', views.setup_face, name='setup_face'),
    path('api/save_admin_image', views.save_admin_image, name='save_admin_image'),

    # admin
    path('admin/', views.admin_panel, name='admin_panel'),
    path('admin', views.admin_panel),
    path('admin/dashboard', views.admin_dashboard, name='admin_dashboard'),
    path('admin/candidates', views.admin_candidates, name='admin_candidates'),
    path('admin/candidate/farmer/add', views.admin_add_farmer, name='admin_add_farmer'),
    path('admin/candidate/farmer/edit/<int:farmer_id>', views.admin_edit_farmer, name='admin_edit_farmer'),
    path('admin/candidate/farmer/delete/<int:farmer_id>', views.admin_delete_farmer, name='admin_delete_farmer'),
    path('admin/candidate/company/add', views.admin_add_company, name='admin_add_company'),
    path('admin/candidate/company/edit/<int:company_id>', views.admin_edit_company, name='admin_edit_company'),
    path('admin/candidate/company/delete/<int:company_id>', views.admin_delete_company, name='admin_delete_company'),
    path('admin/candidate/supplier/add', views.admin_add_supplier, name='admin_add_supplier'),
    path('admin/candidate/supplier/edit/<int:supplier_id>', views.admin_edit_supplier, name='admin_edit_supplier'),
    path('admin/candidate/supplier/delete/<int:supplier_id>', views.admin_delete_supplier, name='admin_delete_supplier'),
    path('admin/candidate/supplier/toggle/<int:supplier_id>', views.admin_toggle_supplier_status, name='admin_toggle_supplier_status'),
    path('admin/waste/delete/<int:waste_id>', views.admin_delete_waste, name='admin_delete_waste'),
    path('admin/request/delete/<int:request_id>', views.admin_delete_request, name='admin_delete_request'),
    path('admin/manage_waste', views.manage_waste, name='manage_waste'),
    path('admin/manage_requests', views.manage_requests, name='manage_requests'),
    path('admin/update_request', views.update_request, name='update_request'),
    path('admin/approve_waste/<int:waste_id>', views.approve_waste, name='approve_waste'),
    path('admin/reject_waste/<int:waste_id>', views.reject_waste, name='reject_waste'),
    path('admin/reports', views.admin_report, name='admin_report'),
    path('admin/manage_pricing', views.manage_pricing, name='manage_pricing'),
    path('admin/payout_requests', views.admin_payout_requests, name='admin_payout_requests'),
    path('admin/payout/<int:payout_id>/update', views.admin_update_payout, name='admin_update_payout'),

    # company
    path('company/dashboard', views.company_dashboard, name='company_dashboard'),
    path('company/purchase_waste', views.purchase_waste, name='purchase_waste'),
    path('company/purchase_action', views.purchase_action, name='purchase_action'),
    path('company/view_waste', views.view_waste, name='view_waste'),
    path('company/purchase_history', views.purchase_history, name='purchase_history'),
    path('company/manage_fertilizers', views.manage_fertilizers, name='manage_fertilizers'),
    path('company/payout_requests', views.company_payout_requests, name='company_payout_requests'),
    path('company/profile', views.company_profile, name='company_profile'),

    # farmer
    path('farmer/dashboard', views.farmer_dashboard, name='farmer_dashboard'),
    path('farmer/packages', views.farmer_packages, name='farmer_packages'),
    path('farmer/buy_package', views.farmer_buy_package, name='farmer_buy_package'),
    path('farmer/request', views.farmer_request, name='farmer_request'),
    path('farmer/add_waste', views.add_waste, name='add_waste'),
    path('farmer/review', views.farmer_review, name='farmer_review'),
    path('farmer/profile', views.farmer_profile, name='farmer_profile'),

    # supplier / transport hiring
    path('supplier/dashboard', views.supplier_dashboard, name='supplier_dashboard'),
    path('supplier/toggle_status', views.supplier_toggle_status, name='supplier_toggle_status'),
    path('supplier/hire/<int:hire_id>/update', views.supplier_update_hire, name='supplier_update_hire'),
    path('hire_supplier', views.hire_supplier, name='hire_supplier'),

    # chatbot
    path('chatbot', views.chatbot, name='chatbot'),
]
